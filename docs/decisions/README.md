# Decisions

The rules of the code of this repository, one file per rule. Each says the rule, the test that fails when the code
breaks it, why, the files, and what not to do. Read this list first; open a decision only when your change touches it.

The rules of the core are in [invisible_core](https://github.com/oss-invisible/core) (`docs/decisions/`), and those of
the engine in [firefox_antidetect_patch](https://github.com/oss-invisible/firefox_antidetect_patch) (`docs/decisions/`).

| Id | Rule |
|---|---|
| [wrapper-01](wrapper-01-playwright-surface-and-named-refusals.md) | The surface is Playwright's, and what is outside it is refused by name. |
| [wrapper-02](wrapper-02-vendored-playwright-client.md) | The Playwright client is vendored, pinned to the seal, and Firefox only. |
| [wrapper-03](wrapper-03-every-engine-goes-through-the-seal.md) | Every engine goes through the seal check, before and after the launch. |
| [wrapper-04](wrapper-04-one-in-process-transport.md) | One Juggler server, inside the Python process that launched the browser. |
| [wrapper-05](wrapper-05-live-objects-and-one-event-registry.md) | The server keeps only live objects, and one registry holds the event subscribers. |
| [wrapper-06](wrapper-06-one-server-operation-per-api-name.md) | One server operation per API name, and action options read in one place. |
| [wrapper-07](wrapper-07-identity-before-the-first-launch.md) | The identity is applied before the first launch and at the creation of each context. |
| [wrapper-08](wrapper-08-caller-proxy-routed-or-refused.md) | The proxy of the caller is the road of the page, or the launch is refused. |
| [wrapper-09](wrapper-09-route-stays-in-the-perimeter.md) | Route stays inside the perimeter, with explicit refusals and ordinary headers. |
| [wrapper-10](wrapper-10-cursor-path-drawn-in-python.md) | The path of the cursor is drawn in Python, by the server of the wrapper. |
| [wrapper-11](wrapper-11-variability-and-rhythm-from-the-seed.md) | The variability and the rhythm of the hand come from the seed of the session. |
| [wrapper-12](wrapper-12-pointer-visible-in-the-window-only.md) | The pointer is visible in the window, never in the page. |
| [wrapper-13](wrapper-13-hidden-session-is-a-real-window-and-live-screencast.md) | A hidden session is a real window on a hidden display, and the screencast is live. |
| [wrapper-14](wrapper-14-no-timed-wait-the-tab-waits-for-the-event.md) | No timed wait, the tab waits for the event. |
| [wrapper-15](wrapper-15-cli-with-two-commands.md) | The CLI has two commands, and no cache management. |
| [wrapper-16](wrapper-16-narrow-public-surface-core-is-the-one-implementation.md) | A narrow public surface, and the core is the one implementation. |
| [wrapper-17](wrapper-17-a-difference-from-retail-cites-its-stock-test.md) | A written gap with retail or stock needs the test that compares it. |
