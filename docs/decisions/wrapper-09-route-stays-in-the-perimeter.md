# wrapper-09: route stays inside the perimeter, with explicit refusals and ordinary headers

**Rule.** `page.route` and `context.route` are served, and a configuration that cannot honour them is refused.
- `page.route` and `context.route` are inside the perimeter. The handlers of the page run before those of the context.
- When the browser was launched with `dom.serviceWorkers.enabled=false`, `route()` refuses (`require_interception` in `server.py`). `dom.serviceWorkers.enabled` stays true: with false, no request reaches `context.route`.
- `service_workers="block"` sends `Browser.setServiceWorkersBlocked` to the context, and the requests of the page stay in front of `route()`.
- The interception of a context is a boolean on the protocol. The client filters by URL and continues the requests it does not need.
- `page.route` sends only `Network.setRequestInterception`. It does not send `Page.setCacheDisabled`. `context.route` sends `Browser.setRequestInterception` and, with the same flag, `Browser.setCacheDisabled` (`op_set_interception` of the context, `server.py`). The wrapper sets no `LOAD_BYPASS_CACHE` for interception.
- A route rewrites the request and sends it through another channel. With a route active the order of the headers is the order of a request without a route: the order is read from the original channel and put back on the final channel after internal redirects (`NetworkObserver.js`).

**Enforced by.** `tests/test_route_e2e.py::test_a_route_without_service_workers_refuses_instead_of_ignoring` fails when a route is accepted in a browser that cannot intercept. `tests/test_service_workers_blocked.py::test_block_rejects_registration_and_keeps_routes` and `::test_block_is_context_local_and_keeps_ordinary_workers` fail when blocking service workers drops the routes or leaks into other contexts. `tests/test_service_worker_options.py::test_block_command_precedes_context_exposure_and_other_options` and `::test_unblocked_contexts_do_not_send_a_worker_command` fail when the block command changes its place or is sent for a context that did not ask for it. `tests/test_a_context_route_disables_the_cache.py::test_a_route_disables_the_cache_of_its_context` and `::test_the_last_route_gone_enables_the_cache_again` fail when the cache command of a context route changes. `tests/test_route_header_order_e2e.py::test_a_route_sends_the_headers_a_request_without_one_sends` and `::test_an_empty_header_survives_a_route` fail when a route changes the headers or their order.

**Why.** An option that is ignored in silence lies to the caller, and a route that is accepted and never runs is worse than none: a guard that stops no request leaves the caller believing it is protected. A routed request has to look like an ordinary one, so the headers keep the order of a request without a route.

**Files.** `src/invisible_playwright/_juggler/server.py`, `firefox_antidetect_patch: automation/juggler/src/juggler/NetworkObserver.js`.

**Don't.**
- Take `route` out of the perimeter.
- Send `Page.setCacheDisabled`, set `LOAD_BYPASS_CACHE`, or set `dom.serviceWorkers.enabled` to false.
- Rebuild the headers in the wrapper.
