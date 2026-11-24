# Agent Rocko / Field Manual 001

## Direction

An industrial editorial product site, not an online version of the desktop app.
Graphite, warm paper, cobalt, oversized condensed typography, fine rules,
asymmetric composition, and Rocko's illustrated fluffy-cyborg identity.
The white and blue sections change the pacing rather than repeating feature
cards. Think / Build / Create are honest, illustrative product directions.

Motion is confined to pointer parallax, section reveals, scroll progress, and a
small signal traveling through the workflow diagram. It can be paused and
respects the visitor's reduced-motion preference. No autoplay audio/video,
tracking, fabricated performance statistics, or live-app connection.

## Layout system (2026-10-05 redesign)

- Content caps at 2000px with even side margins; the header is sticky and every
  section is a one-screen panel, so a nav jump never shows two colour bands at once.
- The hero headline is sized from the space beside Rocko (container units), keeping a
  ~26–68px gap at every desktop size instead of a dead zone on wide screens.
- Rocko is presented as "Fig. 1": thin leader lines and numbered markers, like a
  technical drawing, keyed in the caption. The artwork file is still untouched.
- Deliberately avoided: gradient blobs, glassmorphism, glows, rounded feature cards,
  icon grids, pill badges, HUD corner brackets, and stock "AI" imagery. Structure
  comes from rules, ledgers, numbering, and scale contrast instead.

## Selected branding / concept 15

The owner selected `15-cobalt-cyborg-bold-mark.png`: the illustrated style of
concept 01, integrated cyborg facial plates inspired by concept 04, and no
headset, earpiece, microphone, or headband.

- Selected source: `website/branding/rocko-cyborg-round-2-2026-10-04/15-cobalt-cyborg-bold-mark.png`.
- Public copy: `website/site/assets/rocko-mascot.png`, 1254 x 1254 RGBA PNG.
- The selected pixels and transparency are preserved unchanged; SHA-256
  matches the selected source. No new generation or artistic edits were made
  while integrating it into the website.
- Used as the hero artwork, a 56-pixel header mark, and the PNG browser icon.
- The square artwork has its own desktop column and stacks below the copy on
  mobile; it is not blended over the headline or cropped into a background.
- Existing decorative motion, keyboard behavior, password protection, and
  static-only product boundary are retained. The desktop app is unchanged.
- Exact generation prompts and reference roles are retained in the selected
  concept folder's `prompts.json`.

## Original generated asset / retained exploration

- Built-in image generation tool, not API/CLI fallback.
- Asset: `website/site/assets/signal-engine.png`, original 1672 x 941 PNG.
- Generated source retained at
  `C:/Users/chris/.codex/generated_images/019fba40-ed73-7700-8a55-c8c7550089fd/exec-67d8b011-d66c-4eef-b6d6-42c0d264daca.png`.
- Original generated pixels are copied unchanged. Composition, blending, and
  motion are implemented by the page's CSS/JavaScript.
- This artwork is a metaphor, not a photograph or claim of physical hardware.

### Final generation prompt

Use case: stylized-concept

Asset type: original premium website hero artwork for Agent Rocko, a local
desktop AI and creative workspace. This is a visual metaphor, not a picture of
a sold hardware product.

Primary request: create a stunning, exceptionally art-directed industrial
signal engine, an asymmetric compact sculptural assembly of many precisely
machined dark graphite fins and angular slate-like plates, organized around a
sharp illuminated cobalt-blue inner channel. The geometry should feel
engineered, tactile, and surprising, with clear individual layers, satin metal
edges, subtle micro-scratches and physically believable reflected light. A few
structural members fan outward, like a fractured geological formation refined
into a precision instrument. Not a sphere, not a torus, not a cube of circuitry.

Scene/backdrop: seamless near-black studio, background color close to #0b0d0f.
Object occupies the center-right of a wide landscape composition, with generous
near-black breathing room on all edges. No floor horizon, no pedestal, no
environment props. Keep the full silhouette visible.

Style/medium: cinematic high-end 3D product photography with fine analog grain
and restrained industrial realism; crisp silhouette and detailed highlights,
not soft generic concept art. Slight three-quarter view looking into the blue
inner channel. The object should have a diagonal upward gesture.

Lighting/mood: precise hard white rim light on silver edges, cobalt light inside
the object, dark but highly readable material surfaces. Dramatic and confident,
with some cool electric-blue reflections. No hazy neon halo.

Color palette: near-black graphite, brushed dark silver, vibrant cobalt #3159ff,
tiny restrained icy-blue highlights. No purple or pink.

Composition: wide landscape asset intended to sit in the right side of an
asymmetrical editorial website hero. A highly compelling single sculpture, not
a busy abstract background. No text space burned into image beyond natural
black margins.

Constraints: no text, letters, logos, labels, UI, watermark, humanoid robot,
brain, hand, stars, fog, wireframe globe, glowing orb, generic floating
translucent glass shapes, or rainbow gradient. This must be a distinctive
commissioned visual, not a stock AI SaaS illustration.

## Fonts

Barlow Condensed Bold and IBM Plex Sans/Mono, self-hosted WOFF2 files originally
served by Google's official Fonts service. Licenses are retained alongside
the project in `source-fonts/` and alongside the served fonts.

## Technical references

- Reduced motion: https://developer.mozilla.org/en-US/docs/Web/CSS/@media/prefers-reduced-motion
- Section observation: https://developer.mozilla.org/en-US/docs/Web/API/Intersection_Observer_API
- Barlow: https://fonts.google.com/specimen/Barlow+Condensed
- IBM Plex Mono: https://fonts.google.com/specimen/IBM+Plex+Mono
