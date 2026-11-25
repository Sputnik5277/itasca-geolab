export function isParityErrorPass(
  row: { max_err_pct?: unknown; err_pass?: unknown } | null | undefined,
): boolean {
  if (!row || row.max_err_pct === null || row.max_err_pct === undefined || row.max_err_pct === "") {
    return false;
  }
  const n = Number(row.max_err_pct);
  if (!Number.isFinite(n)) return false;
  if (typeof row.err_pass === "boolean") return row.err_pass;
  return n <= 2.0;
}
