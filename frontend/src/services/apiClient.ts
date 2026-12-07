// Runtime configuration for the generated OpenAPI client.
//
// The generator emits a fully typed client under `./api`, but leaves `OpenAPI.BASE`
// as an empty string so the generated URLs are relative (e.g. `/api/v1/...`). To keep
// parity with the previous hand-written client — which targeted the FastAPI backend on
// port 8000 of the page's hostname — this module wires `OpenAPI.BASE` to that same
// origin on import. Side-effecting the import once from the app entry-point is
// sufficient; service classes read `OpenAPI` lazily at request time.

import { OpenAPI } from '../../generated/api';
import { getToken } from '../core/authToken';

// @intent:INT-0088 Facades are the only callers of the generated client and return typed entities
const configuredBase = (() => {
  if (typeof window === 'undefined') {
    return '';
  }
  const { protocol, hostname, port } = window.location;

  // The Vite dev server always proxies — on whatever port it ended up
  // on (5174, 5175, … when 5173 is taken). A direct :8000 base there
  // would send *system* routes (``/api/v1/settings``, macros CRUD,
  // machineconfig) to the machine backend and 404 them.
  if (import.meta.env.DEV) {
    return '';
  }

  // Vite dev (5173), vite preview (4173), standard HTTP/HTTPS (empty string, 80, 443),
  // and the Nginx HTTPS appliance port (8080) all proxy `/api` to the backend.
  // Leaving BASE empty keeps requests on the same origin, avoiding CORS and
  // mixed-content blocks.
  const isReverseProxied =
    port === '' ||
    port === '80' ||
    port === '443' ||
    port === '8080' ||
    port === '5173' ||
    port === '4173';

  if (isReverseProxied) {
    return '';
  }

  // Fallback for raw development setups (like running raw on Windows without Nginx)
  // where the frontend isn't proxying API requests and must hit uvicorn directly.
  return `${protocol}//${hostname}:8000`;
})();

OpenAPI.BASE = configuredBase;
// The logged-in account's session token on every request (#131); none =
// a viewer. Read per request, so a login applies at once.
OpenAPI.TOKEN = async () => getToken() ?? '';

export { OpenAPI };