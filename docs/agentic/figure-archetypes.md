# 图式样本库：现有案例里已经有的版式

> 15 个来源（13 个已收口案例 + SRM / RockTesting 两个官方教程），共 50 个 Plot。
> 全部由 `itasca_official_plots` 解码各自的 `.prj` 得到，不是凭印象。

## 一、按来源逐个数（"这个案例都出过什么图"）

| 来源 | Plot | 桶 | 图元构成 |
| --- | --- | --- | --- |
| rockslide | `templates` | Plots | ball,ball,ball,ball,ball,ball,ball,ball,ball,ball,ball,ball |
| rockslide | `Perspective_10` | HiddenPlots | geometry,ball |
| rockslide | `Perspective_20` | HiddenPlots | geometry,ball |
| rockslide | `slope` | HiddenPlots | geometry,ball |
| tunnelbbm | `slip` | HiddenPlots | ball,fracture |
| tunnelbbm | `disp` | HiddenPlots | ball |
| tunnelbbm | `failure` | HiddenPlots | chart,fracture,fracture,fracture,fracture |
| tunnelbbm | `fragment` | HiddenPlots | ball,ball,ball,ball |
| tunnelbbm | `geometry` | HiddenPlots | ball,ball,ball |
| tunnelbbm | `stress` | HiddenPlots | ball,ball |
| buttress | `the_system` | Plots | ball,ball,ball |
| slidingwedge | `the_system` | Plots | ball,chart |
| pullout | `Grout Stress` | Plots | unknown,ball,geometry,ball,geometry |
| pullout | `Grout Stress History` | HiddenPlots | chart |
| pullout | `Axial Force` | HiddenPlots | ball,geometry,unknown,ball,geometry |
| pullout | `Force History` | HiddenPlots | chart |
| arraystrength | `system2` | Plots | ball,unknown |
| arraystrength | `system1` | HiddenPlots | ball,unknown |
| granulometry | `system` | Plots | ball,chart |
| restitution | `Plot06` | Plots | empty |
| restitution | `dp_mode1` | HiddenPlots | chart |
| restitution | `Plot05` | HiddenPlots | empty |
| restitution | `rest_coeff` | HiddenPlots | chart |
| restitution | `dp_mode0` | HiddenPlots | chart |
| restitution | `system` | HiddenPlots | geometry,ball |
| shearpull | `Pullout` | Plots | chart |
| shearpull | `Blocks` | HiddenPlots | ball,geometry |
| shearpull | `Shear` | HiddenPlots | chart |
| softbonded | `poiss` | Plots | chart |
| softbonded | `triax` | HiddenPlots | chart |
| softbonded | `stress vs strain` | HiddenPlots | chart |
| softbonded | `strain` | HiddenPlots | chart |
| softbonded | `emod_secant` | HiddenPlots | chart |
| softbonded | `system` | HiddenPlots | geometry,ball,ball,ball,geometry,unknown |
| softbonded | `stress` | HiddenPlots | chart |
| softbonded | `aratio` | HiddenPlots | chart |
| sleevedtriaxial | `Displacements` | HiddenPlots | ball,geometry |
| sleevedtriaxial | `ModelGeometry` | HiddenPlots | ball,geometry,geometry |
| sleevedtriaxial | `ContactForces` | HiddenPlots | ball,geometry |
| sleevedtriaxial | `TestResults` | HiddenPlots | chart,geometry,ball |
| fragmentation | `volfrag` | Plots | chart |
| fragmentation | `wall forces` | HiddenPlots | chart |
| fragmentation | `system` | HiddenPlots | geometry,ball,ball,fracture |
| bondedassembly | `forces` | Plots | ball,ball |
| bondedassembly | `stresses` | HiddenPlots | chart |
| bondedassembly | `the_system` | HiddenPlots | geometry,ball |
| bondedassembly | `the_system2` | HiddenPlots | geometry,ball,geometry |
| bondedassembly | `force_chains` | HiddenPlots | ball |
| srm | `system` | Plots | ball,ball,fracture |
| rocktest | `system` | Plots | chart,ball,fracture |

## 二、按版式归类（"我要出这种图，谁有现成的"）

| 版式 | 谁有 | 用途 |
| --- | --- | --- |
| **单曲线图**<br>`chart` | pullout·`Grout Stress History` / pullout·`Force History` / restitution·`dp_mode1` / restitution·`rest_coeff` / restitution·`dp_mode0` / shearpull·`Pullout` / shearpull·`Shear` / softbonded·`poiss` / softbonded·`triax` / softbonded·`stress vs strain` / softbonded·`strain` / softbonded·`emod_secant` / softbonded·`stress` / softbonded·`aratio` / fragmentation·`volfrag` / fragmentation·`wall forces` / bondedassembly·`stresses` | one chart page, bound to histories or tables |
| **几何 + 实体**<br>`geometry,ball` | rockslide·`Perspective_10` / rockslide·`Perspective_20` / rockslide·`slope` / restitution·`system` / bondedassembly·`the_system` | boundary and the assembly |
| **实体 + 几何**<br>`ball,geometry` | shearpull·`Blocks` / sleevedtriaxial·`Displacements` / sleevedtriaxial·`ContactForces` | assembly with boundary geometry |
| **单一球图元**<br>`ball` | tunnelbbm·`disp` / bondedassembly·`force_chains` | one layer of balls, coloured by one attribute |
| **三球图元分层**<br>`ball,ball,ball` | tunnelbbm·`geometry` / buttress·`the_system` | three ball layers, typically 实体/接触/属性 |
| **双球图元对照**<br>`ball,ball` | tunnelbbm·`stress` / bondedassembly·`forces` | two ball layers side by side (often one translated copy) |
| **实体 + 曲线同页**<br>`ball,chart` | slidingwedge·`the_system` / granulometry·`system` | model view beside its curve, one page |
| **实体 + 矢量/未知**<br>`ball,unknown` | arraystrength·`system2` / arraystrength·`system1` | specimen plus a vector or force-chain overlay |
| **空图（官方自身 0 图元）**<br>`empty` | restitution·`Plot06` / restitution·`Plot05` | the official project ships an empty page; do not copy this |
| **十二图元模板页**<br>`ball,ball,ball,ball,ball,ball,ball,ball,ball,ball,ball,ball` | rockslide·`templates` | a template page the official project keeps for its own use |
| **实体 + 裂隙**<br>`ball,fracture` | tunnelbbm·`slip` | specimen with its fracture network |
| **曲线 + 四层裂隙**<br>`chart,fracture,fracture,fracture,fracture` | tunnelbbm·`failure` | chart beside four fracture sets (shear/tension split) |
| **四球图元分步**<br>`ball,ball,ball,ball` | tunnelbbm·`fragment` | four layers, typically a staged sequence |
| **锚索力 + 双实体 + 几何**<br>`unknown,ball,geometry,ball,geometry` | pullout·`Grout Stress` | cable force beside two translated assemblies |
| **实体 + 几何 + 矢量 + 实体 + 几何**<br>`ball,geometry,unknown,ball,geometry` | pullout·`Axial Force` | axial-force overlay and a translated pair |
| **六图元复合系统图**<br>`geometry,ball,ball,ball,geometry,unknown` | softbonded·`system` | the richest official system view (geometry, tri-layer balls, unknown) |
| **实体 + 两重几何**<br>`ball,geometry,geometry` | sleevedtriaxial·`ModelGeometry` | assembly inside two nested geometries (sleeve + specimen) |
| **曲线 + 几何 + 实体**<br>`chart,geometry,ball` | sleevedtriaxial·`TestResults` | chart beside a sectioned model |
| **几何 + 双球 + 裂隙（碎块化终态）**<br>`geometry,ball,ball,fracture` | fragmentation·`system` | the fragmentation end state: geometry, two ball layers, fractures |
| **几何 + 实体 + 几何**<br>`geometry,ball,geometry` | bondedassembly·`the_system2` | boundary, assembly, and a second geometry |
| **双球 + 裂隙（SRM 预制裂隙）**<br>`ball,ball,fracture` | srm·`system` | intact specimen and fractured specimen side by side |
| **曲线 + 实体 + 裂隙（单轴压缩主图）**<br>`chart,ball,fracture` | rocktest·`system` | the classic UCS main figure |

## 三、全部 chart 的轴签名（"曲线图的竖轴该写什么"）

| 来源 | Plot | 轴签名 |
| --- | --- | --- |
| tunnelbbm | `failure` | chart / 1 series / X "Step" / Y "Y-Axis" / fixed axes [False, False] |
| slidingwedge | `the_system` | chart / 1 series / X "Step" / Y "Y-Axis" / fixed axes [False, False] |
| pullout | `Grout Stress History` | chart / 2 series / X "z-displacement of cable top node [m] " / Y "Grout Stress [Pa]" / fixed axes [True, False] |
| pullout | `Force History` | chart / 1 series / X "z-dsplacement of cable top node [m] " / Y "Pull Force [N]" / fixed axes [True, False] |
| granulometry | `system` | chart / 3 series / X "Diameter [m]" / Y "Fraction Passing [%]" / fixed axes [False, False] |
| restitution | `dp_mode1` | chart / 16 series / X "Mechanical Age [time]" / Y "Z-Position [length]" / fixed axes [False, False] |
| restitution | `rest_coeff` | chart / 3 series / X "Critical Damping Ratio [-]" / Y "Restitution Coefficient [-]" / fixed axes [False, False] |
| restitution | `dp_mode0` | chart / 16 series / X "Mechanical Age [time]" / Y "Z-Position [length]" / fixed axes [False, False] |
| shearpull | `Pullout` | chart / 1 series / X "Normal Displacement (m)" / Y "Bolt Contribution (N)" / fixed axes [False, False] |
| shearpull | `Shear` | chart / 1 series / X "Shear Displacement (m)" / Y "Bolt contribution (N)" / fixed axes [False, False] |
| softbonded | `poiss` | chart / 1 series / X "Strain [-]" / Y "Secant Poisson Ratio [-]" / fixed axes [False, False] |
| softbonded | `triax` | chart / 5 series / X "Axial Strain [-]" / Y "Axial Stress [MPa]" / fixed axes [False, False] |
| softbonded | `stress vs strain` | chart / 3 series / X "Axial Strain [-]" / Y "Axial Stress [MPa]" / fixed axes [False, False] |
| softbonded | `strain` | chart / 3 series / X "Step" / Y "Strain [%]" / fixed axes [False, False] |
| softbonded | `emod_secant` | chart / 1 series / X "Strain [-]" / Y "Secant Modulus [GPa]" / fixed axes [False, False] |
| softbonded | `stress` | chart / 3 series / X "Step" / Y "Stress [MPa]" / fixed axes [False, False] |
| softbonded | `aratio` | chart / 1 series / X "Axial Strain [-]" / Y "average ratio" / fixed axes [False, False] |
| sleevedtriaxial | `TestResults` | chart / 1 series / X "% Strain" / Y "Stress (Pa)" / fixed axes [True, True] |
| fragmentation | `volfrag` | chart / 1 series / X "Total Mechanical Time" / Y "Largest fragment volume" / fixed axes [False, False] |
| fragmentation | `wall forces` | chart / 2 series / X "Total Mechanical Time" / Y "Force on Platens" / fixed axes [False, False] |
| bondedassembly | `stresses` | chart / 3 series / X "Step" / Y "Stress" / fixed axes [False, False] |
| rocktest | `system` | chart / 1 series / X "Axial Strain [-]" / Y "Axial Stress [MPa]" / fixed axes [False, False] |
