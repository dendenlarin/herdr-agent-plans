# Changelog

## 2026-12-28 · Maintenance

- Codex proposals stay pending until implementation or a direct `update_plan` event. Rejections and ordinary prompts send no progress instructions and skip `hc`.
- A folder match alone can no longer claim a terminal. The panel hides plans with conflicting app or session information.
- Hook checks report unreadable configs and missing `tomllib`. Checking or editing Codex hooks requires Python 3.11+.
- Hidden panels pause polling and release the folder watch. File read errors appear in the panel and clear on recovery.

Existing hook commands and plan file locations are unchanged. See [Uninstall](README.md#uninstall) to disable the mod or remove it completely.
