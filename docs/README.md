# My AI Agent — Developer Documentation

## Documentation index

- [Portable project context](../PROJECT_CONTEXT.md) — canonical product, architecture and development context
- [Universal agent instructions](../AGENTS.md)
- [Two-agent development workflow](TWO_AGENT_DEVELOPMENT_WORKFLOW.md) — collaboration, isolation, checkpoints and recovery
- [Portable context exporter](../scripts/export_ai_context.py)

- [Extension manifest specification](EXTENSION_MANIFEST.md)


- [Architecture](ARCHITECTURE.md)
- [Repository map](REPOSITORY_MAP.md) — generated
- [Function index](FUNCTION_INDEX.md) — generated
- [Feature code map](FEATURE_CODE_MAP.md) — generated cross-layer implementation references
- [Dependency map](DEPENDENCY_MAP.md) — generated
- [Data flow](DATA_FLOW.md)
- [Feature guide](FEATURE_GUIDE.md)
- [Cleanup audit](CLEANUP_AUDIT.md)
- [Development log](DEVELOPMENT_LOG.md)

- [Experimental coding mode](CODING_MODE.md) — GitHub issue-to-patch workflow and sandbox setup

## Regenerate indexes

From the repository root:

    .venv/bin/python scripts/generate_code_map.py

The generator uses Python's standard library. Python symbols use AST parsing; JavaScript and Rust use best-effort declaration matching.

## Maintenance

1. Update relevant documentation when behavior or architecture changes.
2. Regenerate indexes after source changes.
3. Review generated diffs before committing.
4. Never document secrets, credentials, databases, pending-action contents, or personal data.
5. Record uncertain cleanup candidates for investigation; do not delete them blindly.

## Issue completion gate

A GitHub issue is not complete until its implementation has been tested and its documentation/log updates have been committed and merged.

For every issue:
1. Implement the change on its feature branch and run the relevant automated and manual checks.
2. Before closing the issue, update `DEVELOPMENT_LOG.md` with the issue number, a concise description of the change, and actual verification results.
3. Update the relevant feature, data-flow, architecture, API, or setup documentation when behavior or implementation guidance changes. Do not add unnecessary edits to unrelated documents.
4. If source files changed, regenerate the generated indexes with the command above and review the generated diffs.
5. Include the documentation updates in the issue's PR/merge. Close the GitHub issue only after the implementation and required documentation are merged and verified.

If documentation is insufficient to locate or understand the affected code, first identify the missing documentation and update the relevant map/guide. Do not begin broad line-by-line source searching as the default.
