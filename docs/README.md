# Frisbee — Developer Documentation

## Documentation index
- [Extension manifest specification](EXTENSION_MANIFEST.md)


- [Experimental coding mode](CODING_MODE.md) — GitHub issue-to-patch workflow and sandbox setup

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
- [Provider configuration](PROVIDER_CONFIGURATION.md): configure listed providers and custom third-party API connections.
