# 工具行为（本机实现）

> 从 `itasca-case-loop` 技能迁出（2026-11-09）。这些是**我们自己的工具**的行为，
> 改代码就会变。遇到「改了不生效」「查不到」先看这里。

### 第八条：reference 树查不到 ≠ 引擎不支持（2026-11-07 已补 hybrid）

**当时的坑**：reference 树只收 `structure-cable` / `structure-beam`，没有 `structure-hybrid`，我被迫盲试关键字，烧掉一跳。

**已修**：`structure-hybrid` 已补进 `references/plot-items/`（7 个 contour 属性、5 个 label 属性、5 个 legend 关键字，全部实测确认）。

**但这条规则仍然有效**：**reference 树是人工维护的，永远可能缺项**。

```
reference 树查不到
  -> 不要下结论"不支持"
  -> 用 item create 实测（不被 preflight 拦）
  -> 实测出来就补进树，别让下一个人再盲试
```

**补树的方法**（2026-11-07 实践）：
1. 用 `item create` 逐个探测属性（contour / label 各一遍）
2. 写 `references/plot-items/<type>.json`（照 `structure-beam.json` 格式）
3. 注册进 `index.json` 的 `items` 数组
4. 重启 MCP 服务（`lru_cache` 会缓存 index.json）
5. 用 `browse_doc(path='plot-items <type>')` 验证

**注意**：`query_doc` 走的是预生成搜索索引，**不实时读树**。补完树后 `query_doc` 可能仍不命中，但 `browse_doc` 能读到——这是两条不同通路，不要误判为"没生效"。


### 第十条：模块缓存会让改代码不生效

MCP 服务进程持有 `gui_diag_recipes` 的旧副本。改了文件后，渲染任务**仍执行旧命令**——
日志里能看到旧写法，但文件内容明明已经改了。

**解法**：渲染入口里 `importlib.reload` + **显式守卫**。守卫比 reload 更可靠：

```python
src = inspect.getsource(diag.diag_shearpull_system)
if 'color-options' in src.split('item create structure-hybrid')[1][:200]:
    raise RuntimeError('Stale gui_diag_recipes: recipe still carries color-options')
```

**没有守卫的话，你会以为改好了，实际跑的还是旧的，白白烧掉一跳。**


### 第十条之二：**新建入口**同样会踩模块缓存（2026-11-08 Fragmentation 实测）

第十条写的是「改了配方代码，MCP 进程仍执行旧命令」。它的措辞让人以为这只发生在**编辑已有配方**时。

**新建入口一样会踩。** Fragmentation 这轮新建了 `recipes/fragmentation.py` 与 `render_fragment.py`，
`render_fragment.py` 在**模块级** import 了配方函数：

```python
from itasca_personal.recipes.fragmentation import diag_fragmentation_official_copy   # ❌

class DiagShim:
    diag_fragmentation_official_copy = staticmethod(diag_fragmentation_official_copy)
```

`importlib.reload(recipe_module)` 之后，`DiagShim` 拿的**还是 reload 之前的那个函数对象**，
于是渲染静默跑旧版本，第一次报「标题含分号」，改完分号后**第二次仍然报同样错**——
因为进程里跑的还是第一次那份。

**正确写法**：

```python
def main():
    import itasca_personal.recipes.fragmentation as recipe_module
    importlib.reload(recipe_module)
    shim = DiagShim(recipe_module.diag_fragmentation_official_copy)   # ✅ 在 main() 里取
```

**配套守卫**（比 reload 更可靠）：

```python
for suffix, cn, en in recipe_module.PLOTS.values():
    if ';' in cn or ';' in en:
        raise RuntimeError('Stale fragmentation recipe: caption still carries a semicolon')
```

守卫检查的是**业务特征**（分号），而不是版本号，所以它能在真正跑起来之前就断掉。

**判断信号**：同一个错误在改完代码后**原样重现第二次**，几乎一定是模块缓存，不是改错了。

---


### 第十八条：`query_doc` 不命中 ≠ 索引坏

`ReferenceSearch` 用 **BM25 内存索引**，`load_all` 实时读文件。

补完 reference 树后：
- **旧进程**不命中 = 内存缓存（`_engines` 字典）
- **新进程**第一名 score 20.95

**无需重建索引，重启 MCP 服务即可。**

**验证方法**：新开 Python 进程直接调 `ReferenceSearch.search(...)`，绕过 MCP 服务缓存。


### 第十九条：历史欠账要「归类」不要「补齐」

**2026-11-07 的决策**：5 例 11-06 做的案例（rbsn / callbacks / simplebbm / tabletennis / fishmodel）有笔记有图有 SAV，但**没有渲染脚本**（当时用 `execute_code` 直接出图，门禁还不存在）。

**强行补 = 重做**：重写渲染入口 + 重渲染 + 逐张看图 ≈ 4–6 小时。

**改为归类**：建 `legacy-cases-20261107.json`，写明每例的产出、为什么没闭、恢复成本。

**不要塞进 `case_entrypoints.json`**——preflight 读它并期望每项有 solve/render/work/pinned/stages/figures，塞进去会 KeyError。

**核心认识**：「不知道状态」比「状态不好」更危险——因为不知道就会反复纠结。

