# wrapper-04: one transport, the Juggler server runs inside the Python process

**Rule.** The Playwright client reaches the engine through a Juggler server that runs in the same Python process, and through nothing else.
- The transport is `InProcessTransport`, behind the seam `Transport`, an abstract class with five abstract methods. `make_transport` in `_juggler/transport.py` returns `InProcessTransport`, or `JsonWireTransport` (the same class, passing every message through JSON) when `INVPW_WIRE=json`. No variable selects a driver.
- Blocking Juggler operations run on a small pool of worker threads, not on the asyncio loop.
- A closed pipe raises `TargetClosedError`. `sync_api` and `async_api` export it. It is a different class from the refusal of a page, so a caller tells a refused page from a dead browser by type.
- The arguments of a call travel as protocol parameters, not as text. No value is substituted into the code of the caller, and each value stays data up to the page.

**Enforced by.** `tests/test_fork.py::test_the_node_driver_is_gone` and `::test_no_module_imports_the_removed_driver` fail when the driver tree, the Node module or a module that imports them comes back. `tests/test_no_legacy_in_the_wrapper.py::test_the_transport_module_has_no_driver_switch` fails when the transport module offers a way to choose a driver. `tests/test_the_wire_is_json.py::test_the_wire_transport_hands_the_server_the_text_s_message` and `::test_the_plain_transport_still_passes_the_object_it_is_given` fail when the two transports change what they hand to the server. `tests/test_a_closed_pipe_is_a_closed_target.py::test_a_pipe_that_closes_while_a_call_waits_is_a_closed_target`, `::test_a_call_on_a_pipe_already_closed_is_a_closed_target`, `::test_the_dispatcher_and_the_connection_raise_the_same_class` and `::test_the_public_api_exports_the_type_a_caller_catches` fail when a closed pipe stops raising `TargetClosedError` or the public API stops exporting it. `tests/test_the_argument_does_not_rewrite_the_expression.py::test_the_script_the_page_evaluates_is_the_callers_text`, `::test_no_placeholder_is_left_anywhere_in_the_package` and `::test_the_callers_text_is_evaluated_in_one_place_and_wrapped_in_none` fail when an argument is merged into the text of the caller's code.

**Why.** One process to manage, and one bridge between the client and the server. A caller who can tell a closed browser from a refused page by type does not compare error text. A value that is never turned into script text cannot be read as code.

**Files.** `src/invisible_playwright/_juggler/transport.py`, `src/invisible_playwright/_juggler/server.py`, `src/invisible_playwright/_juggler/_marshal.py`, `src/invisible_playwright/_pw/_impl/_errors.py`, `src/invisible_playwright/sync_api.py`, `src/invisible_playwright/async_api.py`.

**Don't.**
- Bring back `_driver/`, `_node.py`, `PipeTransport` or a Node driver.
- Run a blocking Juggler operation on the asyncio loop.
- Compare the text of an error to learn the reason, or treat a closed pipe as a generic `Error`.
- Build a script by substituting text into the code of the caller.
