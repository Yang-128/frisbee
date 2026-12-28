# Provider Credential Management

## Setup

1. Select a provider.
2. Open its model selector and API-key guide.
3. Obtain an API key from the provider.
4. Enter the key and select Validate and connect.
5. On macOS, optionally select “Remember this API key in macOS Keychain” before connecting.

Keys entered in the form are temporary by default. See [Provider Configuration Management](PROVIDER_CONFIGURATION.md) for credential precedence and provider settings.

## Authentication

Groq, Gemini, OpenRouter, Vercel and ModelScope use fixed provider-controlled
validation endpoints without sending inference requests. ModelScope uses a
Bearer Access Token against its OpenAI-compatible `/v1/models` endpoint.

Kilo, OpenCode, ZenMux and TokenRouter require explicit consent
before saving an unverified key.

Authentication does not establish free-tier eligibility,
remaining quota or compatibility with a particular model.

Custom API connections validate against the configured endpoint's
`/models` route using Bearer authentication and the OpenAI-compatible
`data: [{id: ...}]` response shape. Credential validation uses the same
connection-boundary DNS-pinned transport as inference: it validates all
resolved A/AAAA answers and connects to a validated numeric address while
retaining TLS hostname verification and SNI. The endpoint is the user-saved
HTTPS base URL, never a directory-supplied destination. An API that does not
expose that compatible model-list route can only be connected when the user
explicitly selects the unverified option; Frisbee still validates the URL and
then skips the network request, labeling the credential unverified. This
option does not test connectivity or guarantee chat compatibility.

## Security

- State-changing credential requests require a strict same-origin Origin
  header. Read-only browser GET requests may omit Origin only when
  `Sec-Fetch-Site: same-origin`; loopback client and local-host restrictions
  remain mandatory.
- Validation does not follow HTTP redirects; custom endpoint validation and
  inference also disable inherited environment proxies.
- Custom endpoint requests resolve and validate DNS at the actual TCP
  connection boundary. They do not use a DNS preflight followed by an
  independent hostname resolution.
- Credentials are not included in status responses.
- For custom profiles, remote validation holds a read-side per-profile
  execution lease and occurs outside the registry lock. The profile identity,
  endpoint, and generation are rechecked after lease admission. Endpoint
  changes, deletion, disconnection, or another credential commit wait for
  validation to finish, then compete for the exclusive mutation lease; a
  mutation that commits first invalidates the in-flight attempt before it can
  save a credential.
- Failed validation does not replace existing credentials.
- Credentials entered through the connection form are stored in server memory by default; restarting the server clears them.
- On macOS, users may explicitly save a credential in native Keychain instead.
- Credential lookup priority is session credential, saved macOS Keychain credential, then environment credential.
- Credential status responses and provider-configuration exports do not include secret values.
- Failed validation does not replace an existing credential.
- Removing a session credential exposes the next available credential source; environment credentials are not modified.
- Provider-side revocation must be performed with the provider.

## Limitations

Persistent native Keychain storage is supported on macOS only. Windows and Linux do not currently have an equivalent persistent credential backend; session credentials and environment configuration remain available.
Live authentication and inference compatibility depend on each
provider and account. Authentication does not establish free-tier
eligibility, remaining quota or model compatibility. Free-model
discovery does not guarantee that inference will be free.

## Validation results — November 26, 2026

- All 67 regression tests passed.
- All 17 credential-security tests passed.
- Groq, Gemini and OpenRouter accepted existing valid keys
  and rejected deliberately invalid keys.
- Vercel live validation was skipped because no key was configured.
- No inference requests were sent.
- Existing credentials remained unchanged.
