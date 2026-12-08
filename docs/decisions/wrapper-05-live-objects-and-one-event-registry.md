# wrapper-05: the server keeps only live objects, and one registry holds the event subscribers

**Rule.** The server forgets what is closed, holds events that arrive before their page, and delivers each event once through one registry.
- `Server._objects` holds live objects only. When a page closes, its children leave in `Dispatcher.dispose()`. The client drops the children of a disposed object by itself, so the server sends one `__dispose__` and no more.
- `BrowserDispatcher` holds up to 256 events per session until a `PageDispatcher` exists for it (`BUFFER_CAP`). After that the page handler `_on_juggler_event` takes the events, and each held event is delivered once, in the order it arrived.
- The payload of a console message and of a page error is built once in `server.py` and shared by the log and the live event.
- `EventListeners` in the core, `juggler/connection.py`, is the only registry of subscribers. It is a flat list, and delivery iterates it. An error in one subscriber does not take the event from the others. A subscriber registered twice receives the event once. A page that closes removes its subscribers.
- A dialog is a `DialogDispatcher`, built by `PageDispatcher._on_juggler_event` on `Page.dialogOpened`. It has a guid and a channel and is announced with `__create__` in its constructor, before the `dialog` event of the context.
- Events leave through `Dispatcher.emit` and `Server.send_up`. `InProcessTransport.emit_message` hands them to the client with `call_soon_threadsafe`, and exceptions are translated by `_error_payload` in `transport.py`.

**Enforced by.** `tests/test_juggler_event_listeners.py::test_many_subscribers_do_not_consume_the_python_stack`, `::test_a_subscriber_that_raises_does_not_cost_the_others_their_event`, `::test_registering_the_same_subscriber_twice_delivers_once` and `::test_the_page_dispatcher_unsubscribes_all_three_when_the_page_closes` fail when delivery nests, one failing subscriber hides an event from the rest, a subscriber is registered twice, or the closing code of a page stops detaching its three subscriptions (this last test reads the source of `PageDispatcher`; the behaviour is run by the next one). `::test_a_long_session_does_not_accumulate_subscribers` fails when forty open-and-close cycles leave subscribers or objects in either registry. `tests/test_a_closed_context_leaves_nothing_in_the_registry.py::test_the_registry_is_what_it_was_after_the_contexts_close` and `::test_the_count_of_objects_is_stable_across_cycles` fail when closed objects stay in `Server._objects`, or the dispatcher objects of closed contexts stay alive from one cycle to the next. `tests/test_juggler_event_buffer.py::test_events_of_an_unread_session_are_held_and_replayed_in_order`, `::test_a_session_with_a_reader_is_not_buffered_any_more` and `::test_the_buffer_is_capped` fail when early events are lost, buffered twice, or held without a cap. `tests/test_no_event_of_any_family_is_lost_by_the_hand_over.py::test_one_event_of_each_family_reaches_the_client_once_and_in_order_at_every_point_of_the_hand_over` fails when an event is lost or doubled during the hand over of a page. `tests/test_a_dialog_is_a_protocol_object.py::test_a_dialog_is_announced_with_a_guid_under_its_page_before_the_event` fails when the `dialog` event comes before `__create__`.

**Why.** The client drops the children of a closed object itself, so a server that keeps them holds dead objects for the life of the browser. Some events arrive before a page exists, and dropping them loses a console message or a dialog. Chained subscribers deepen the stack with every page, and past the recursion limit every event fails without a visible error.

**Files.** `src/invisible_playwright/_juggler/dispatcher.py`, `src/invisible_playwright/_juggler/server.py`, `src/invisible_playwright/_juggler/transport.py`, `invisible_core: src/invisible_core/juggler/connection.py`.

**Don't.**
- Drop an event because no page exists yet to receive it.
- Build the console or page-error payload in two places.
- Replace the registry with chained `on_event` closures, which end in `RecursionError`.
- Emit the `dialog` event before the `__create__` of the dialog.
- Hand events to the client without going through `emit_message`.
