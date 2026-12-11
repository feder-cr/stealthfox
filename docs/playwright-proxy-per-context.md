---
title: "Playwright proxy in Python: per-context, and what leaks"
description: "A Playwright proxy per context rotates the exit IP but not the fingerprint. Canvas, GPU, fonts and audio stay identical across contexts. One machine, not many."
parent: "Network, Proxy and WebRTC"
grand_parent: "Guides"
nav_order: 3
---


# Playwright proxy in Python: per-context, and what leaks

**A Playwright proxy per context rotates the exit IP but not the fingerprint.** Every
context in one browser reports the same canvas, GPU, fonts, audio, screen and TLS
handshake, because they all come from one process on one machine. Storage is isolated;
hardware is not.

The recommended pattern for [rotating IPs in Playwright](how-to-rotate-proxies-playwright.md)
is one browser with a proxy per `BrowserContext`. It is in every guide, it is efficient,
and for many jobs it is right.

It also has a consequence nobody states: **a context isolates storage, not hardware.**
Every context in that browser reports the same canvas hash, the same GPU, the same fonts,
the same audio profile and the same screen, because they all come from one browser
process on one machine.

So five contexts on five proxies are not five users. They are one machine appearing from
five countries at once, and the constant fingerprint links them to each other.

This page is what a context actually separates, what it does not, what follows the exit
of a context's proxy and what does not, when the pattern is nonetheless the right choice,
and what to do when it is not.

## Isolated vs shared per context, at a glance

A `BrowserContext` separates storage and the proxy; it shares everything the hardware
reports. In one table:

| Property | Separate per context? |
|---|---|
| Cookies, local storage, session storage, IndexedDB | Yes |
| Cache and service workers | Yes |
| Permissions and their grants | Yes |
| Proxy / exit IP (when set per context) | Yes |
| IPv6, timezone, language and position (when the context has a proxy) | Yes, those of the exit of that proxy |
| Canvas hash | No, shared |
| WebGL renderer and numeric parameters | No, shared |
| Font set, audio profile, speech voices, codecs | No, shared |
| Screen dimensions, `hardwareConcurrency`, `deviceMemory` | No, shared |
| TLS handshake shape | No, shared |
| Timezone, locale and position (when the context has no proxy of its own) | No, those of the launch |

## What a BrowserContext genuinely isolates

Real isolation, and it is useful:

- Cookies and their jars.
- Local storage, session storage, IndexedDB.
- Cache and service workers.
- Permissions and their grants.
- The proxy, when set per context.

Two contexts do not share a login, and that is exactly what the feature is for. If your
job is "log into ten accounts without them seeing each other's cookies", contexts are the
correct tool and this page is not a warning about your use case.

## What it does not isolate

Everything the machine reports about itself, because there is one machine:

- **The canvas hash**, identical across contexts.
- **The WebGL renderer and its numeric parameters.**
  [Which do not vary by GPU anyway](webgl-parameters-are-identical.md).
- **The font set**, which belongs to the host.
  [And is a comparison, not a count](headless-fonts-differ.md).
- **The audio profile**, the speech voice list, the codec support.
- **The screen dimensions** and their relationships.
- **[`hardwareConcurrency`](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/hardwareConcurrency),
  [`deviceMemory`](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/deviceMemory), the storage quota.**
- **The TLS handshake**, which is per connection and identical in shape.
  [And decided below all of this](ja3-ja4-tls-fingerprint.md).

Any single one of those, collected on two of your contexts, says they are the same
machine. Collected by two different sites that share data, it says the same thing across
sites.

The pattern therefore produces the worst of both: **you paid for several IPs and got one
identity**, and the identity now has a suspicious property, which is that it is in
several countries simultaneously.

## The timezone problem the pattern creates, and what follows the exit here

**A timezone resolved from the exit address has to be resolved per exit.** A tool that
resolves it once, at browser launch, resolved it for the launch-time exit, and every
context afterwards carries that zone regardless of where its own proxy leaves from. It
looks like a setting you configured correctly, and it behaves like one that was never
applied to most of the browser: context one leaves from Germany with a German timezone,
context two leaves from Japan with a German timezone. The second one is the mismatch that
[the timezone page](timezone-proxy-mismatch.md) is entirely about, and the recommended
proxy pattern creates it in a tool that decides the zone once.

Here a context with a proxy of its own does not inherit the launch's exit. When you call
`browser.new_context(proxy=...)` the exit of that proxy is measured before the context is
created (once per proxy in a browser, so a second context behind the same proxy does not
measure again), and the context gets what that exit has:

- its **IPv6**: a context whose proxy exits over IPv6 gets IPv6, and one whose proxy has none
  gets none, whatever the launch has;
- its **timezone**, its **language** and its **position**, decided from that exit by the same
  rule the launch uses.

A value you write for the context wins: `timezone_id=`, `locale=` and `geolocation=` in
`new_context` are used as written, and the others still follow the exit. A context with no
proxy of its own keeps the launch's. A context whose proxy exit cannot be seen, and whose zone
you did not write, is refused with the cause, instead of being given another exit's zone.

What this does not change is everything above: the canvas, the GPU, the fonts and the
rest are one machine's, and a context behind a proxy in another country still reports them.
WebRTC uses the proxy of each context for its UDP, and
[has its own failure mode behind a proxy](webrtc-leak-proxy.md).

## When per-context proxies are still right

Be fair to the pattern. It is the correct choice when:

- **The sites do not fingerprint**, which covers a great deal of ordinary work.
- **You need many logins, not many identities.** Ten accounts on one machine is a normal
  thing for a real person to have, and cookie isolation is the actual requirement.
- **You are optimising cost.** One browser process is far cheaper than ten, and if
  nothing is comparing hardware across sessions the saving is free.
- **The IP is the only thing being rate limited**, which is common.

The mistake is not using the pattern. It is using it while believing it produces separate
users.

## What to do when you need separate identities

One identity is one machine, which means one browser process with its own seeded
fingerprint:

```python
# separate identities: separate processes, separate seeds, separate proxies
with InvisiblePlaywright(seed=42, proxy=proxy_de) as browser: ...
with InvisiblePlaywright(seed=99, proxy=proxy_jp) as browser: ...
```

Each launch resolves its own timezone and locale from its own exit, and each carries a
different canvas, GPU, font set and audio profile because those come from the seed.

It costs more. Several browser processes use more memory than several contexts in one,
and that is the real trade. The question to ask is which resource you are short of: if it
is memory, contexts; if it is identities, processes.

### A middle path

Contexts inside one process, one proxy for the whole process, and a separate process per
country. You get cookie isolation cheaply, and the sessions that share a fingerprint also
share an address, so nothing contradicts anything.

## Conclusion

A context is a storage boundary. It was designed to keep cookies apart, it does that
well, and it was never designed to make one machine look like several.

If your target only counts requests per IP, rotate proxies per context and enjoy the
savings. If your target compares sessions, rotate processes, because the fingerprint is
what it is comparing and the fingerprint does not change between contexts.

And whichever you choose, the timezone and locale must follow the exit each session
actually leaves from, since that is the mismatch this pattern most reliably creates: here
a context with its own proxy follows that proxy's exit unless you wrote its own values.

## Short answers to the questions that lead here

**Can I set a different proxy per context in Playwright?** Yes, that is the standard way
to rotate. The proxy is fixed when the context is created and cannot be swapped
afterwards.

**Do separate contexts have separate fingerprints?** No. They share the browser process,
so canvas, WebGL, fonts, audio and screen are identical.

**Is one browser with many contexts detectable?** Not by itself. It becomes detectable
when the contexts claim to be in different places while reporting the same hardware.

**How do I rotate IPs properly then?** Per context if you only need a different address.
Per process if you need a different identity.

**Why is my timezone wrong on some contexts?** In a tool that resolves it once, at
launch, it is the launch-time exit's. Here a context with a proxy of its own takes the
timezone, language and position of that proxy's exit, and a context without one keeps the
launch's; a value you wrote for the context is used as written.

**Does a new context reset the fingerprint?** No. Only a new browser with a different
seed does.

**See also:** [when the timezone does not match the proxy](timezone-proxy-mismatch.md),
[why you should not set the user agent](playwright-user-agent.md), which is the same
mistake on a different value,
[how to isolate identities with a context per session](isolate-identities-browser-context-per-session.md),
and [Playwright SOCKS5 proxy with authentication](playwright-socks5-proxy-authentication.md).

## Sources

- Playwright's proxy option at browser and context level, and its behaviour of fixing the
  proxy at creation time: [Playwright network documentation](https://playwright.dev/python/docs/network).
- `navigator.hardwareConcurrency` and `navigator.deviceMemory`, two of the shared values
  listed above: [MDN: hardwareConcurrency](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/hardwareConcurrency),
  [MDN: deviceMemory](https://developer.mozilla.org/en-US/docs/Web/API/Navigator/deviceMemory).
- The surfaces listed above are each documented on their own page, linked in place.
- This project resolves the timezone, locale and position of the launch from the exit of the launch,
  and of a context with a proxy of its own from the exit of that proxy; one identity is still one launch.

---

*From the notes of [invisible_playwright](https://github.com/oss-invisible/playwright),
a Firefox patched at the C++ level. The per-context pattern is fine and widely correct;
this page exists because it is recommended without its consequence attached.*
