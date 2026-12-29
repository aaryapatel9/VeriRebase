# Local development security

Use fictional documents and keep the services on loopback. Local HTTP, API-key access, unencrypted source storage and indefinite history are intended for development. The dashboard holds its key in page memory until reload. Protect the database volume, .env file and terminal history. Changing LOCAL_KEY alone will not revoke an existing key.

Production deployment requires operator sessions, key lifecycle management, request limits, retention and deletion controls, auditing and a security review. Never submit keys, original documents or sensitive logs to public issues. Contact the maintainer privately for security reports.

Answers, claims, source passages, quoted evidence and backups may contain sensitive information. Use opaque user references. An optional extraction endpoint receives answer text for every project served by that worker. Only configure an endpoint authorized for all those projects. The optional CPU model server binds to loopback and has no authentication. Treat generated classifications as uncertain and review them against the exact recorded excerpts.
