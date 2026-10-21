# bcs-minutes-client Context

Provides the MinutesWorkerPort HTTP implementation. Consumes only service-api and
HTTP/serialization utilities. No domain policy, repository, bootstrap or adapter
dependencies. Bootstrap supplies endpoint and token; this crate never reads env.
Requests are single-attempt, authenticated, time-bounded and do not follow redirects.
Response and transport errors never include body/credentials in returned errors.

The same injected port supports POST /brief and GET /brief/{key} for immutable
Bot/cutoff bindings. No separate LLM client or authorization policy is added.

Prepare sends the selected service-api protocol. Output matters/protocol deserialize
through the additive BotBrief DTO; ownership and protocol-binding policy remain
in the application, not in this HTTP client.
