/**
 * Build the citation-export path for a project.
 *
 * `paper_id` is repeatable on the backend, so a subset is sent as one parameter
 * per paper. When every paper in `allIds` is selected we omit `paper_id`
 * entirely: that keeps the existing whole-project export (and its stable
 * download filenames) unchanged.
 *
 * `selectedIds` is intersected with `allIds` in list order, which makes the
 * generated URL deterministic even if the caller passes an unordered set.
 */
export function citationExportPath(
  projectId: string,
  format: string,
  selectedIds: readonly string[],
  allIds: readonly string[],
): string {
  const selected = new Set(selectedIds);
  const chosen = allIds.filter((id) => selected.has(id));
  const params = new URLSearchParams({ format });
  if (chosen.length !== allIds.length) {
    for (const id of chosen) params.append("paper_id", id);
  }
  return `/projects/${projectId}/papers/export?${params.toString()}`;
}
