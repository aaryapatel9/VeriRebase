# Local development security

Change events retain before and after text in the database. VR_CHANGE_LLM is off by default. Enabling it allows unresolved source passages from any project on the worker to reach the configured extraction endpoint. Keep it off unless that endpoint is authorized to process both versions.

Use fictional documents and keep the services on loopback. Local HTTP, API-key access, unencrypted source storage and indefinite history are intended for development. The dashboard holds its key in page memory until reload. Protect the database volume, .env file and terminal history. Changing LOCAL_KEY alone will not revoke an existing key.

Production deployment requires operator sessions, key lifecycle management, request limits, retention and deletion controls, auditing and a security review. Never submit keys, original documents or sensitive logs to public issues. Contact the maintainer privately for security reports.

Answers, claims, source passages, quoted evidence and backups may contain sensitive information. Use opaque user references. An optional extraction endpoint receives answer text for every project served by that worker. Only configure an endpoint authorized for all those projects. The optional CPU model server binds to loopback and has no authentication. Treat generated classifications as uncertain and review them against the exact recorded excerpts.

Impact snapshots retain original and revised quotes, applicability metadata and model scores. Source withdrawal preserves historical content, including prior snapshots. Restrict project read keys and backups accordingly. Revalidation uses local rules and optional local models. It does not send corrections.
