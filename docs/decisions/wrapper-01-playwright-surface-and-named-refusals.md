# wrapper-01: the surface is Playwright's, and what is outside it is refused by name

**Rule.** The public API is the Playwright API. What the wrapper does not implement is refused by name, never degraded in silence.
- The wrapper adds no method and no parameter to the Playwright API.
- An operation outside the perimeter is refused with a sentence that names the feature it belongs to. The names are the table `OUTSIDE` in `perimeter.py`.
- Objects that the protocol requires and the wrapper does not implement (tracing, the debugger, the request context) are created as `RefusingDispatcher` objects. A call on them refuses with a reason. The exceptions are the calls the client makes by itself while closing, which are answered with nothing to do: `tracingStop` and `tracingStopChunk`, and `dispose` of the request context.
- A refusal that is not a whole feature is declared too: `NO_ENGINE_COMMAND`, `FIXED_AT_BUILD`, `NOT_WIRED_YET` and `WITHDRAWN` in `perimeter.py` for whole operations, and `REFUSED_PARAMETERS` for one parameter of a served operation. A refusal that no table names is an error.
- The test for leaving an API out is the path of its commands. What the client sends on its own cannot be left out by name. `COURTESY` answers only those few calls, with the minimum, and each entry names the client call that sends it.

**Enforced by.** `tests/test_juggler_transport.py::test_an_out_of_perimeter_call_NAMES_THE_FEATURE` and `::test_an_out_of_perimeter_object_refuses_with_a_REASON` fail when a refusal stops naming the feature or the reason. `::test_a_GAP_and_a_DECISION_do_not_read_the_same` fails when a missing in-perimeter method reads like a decision. `::test_the_perimeter_and_the_courtesy_list_do_not_OVERLAP_by_accident` and `::test_every_courtesy_entry_says_WHO_calls_it` fail when `COURTESY` answers an operation that is inside the perimeter, or an entry does not name its caller. `tests/test_every_refusal_is_declared.py::test_every_inline_refusal_is_declared_in_the_perimeter`, `::test_every_declared_refusal_is_still_refused`, `::test_every_parameter_refusal_is_declared_in_the_perimeter` and `::test_every_declared_parameter_refusal_is_still_raised` fail when a refusal is written in the server and not declared, or declared and not raised. `tests/test_every_wire_method_is_served_or_refused.py::test_every_send_of_the_client_has_a_channel` fails when a method the client sends maps to no channel. `::test_the_wire_method_budget_matches_the_code` fails when a method the client sends is neither served, refused nor listed in the budget of known holes (`tests/gates/wire_method_debt.json`), or when a budget entry is no longer a hole.

**Why.** Code written for Playwright changes only its import. A silent degradation (valid files with empty bodies) raises no error, and a caller cannot tell it from a working feature. A refusal that names the feature tells the caller where the limit is.

**Files.** `src/invisible_playwright/_juggler/perimeter.py`, `src/invisible_playwright/_juggler/server.py`, `src/invisible_playwright/_juggler/remote.py`.

**Don't.**
- Add a method or a parameter to the wrapper.
- Return a no-op, an empty result or an `AttributeError` for an operation that is left out.
- Leave out by name an API whose commands the client sends on its own.
- Add an entry to `COURTESY` without the name of the client call that sends it.
