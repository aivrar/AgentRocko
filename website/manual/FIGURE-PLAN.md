# Manual figure plan

The six existing images are listed in [figures/README.md](figures/README.md). They came from an older UI walk. The Welcome image already differs from the Tester renderer and must not be presented as the current screen. Recheck every candidate against the build being documented before using it. Do not start or control a running app during the current writing pass.

Each page chapter also has specific figure notes. This list brings the most useful shots together in a capture order; it does not replace those notes.

| Priority | Chapter and proposed figure | Purpose and state | Candidate |
| --- | --- | --- | --- |
| 1 | Window / Home | Full window, sidebar expanded, groups and tab rail visible; 1440×900 | `01-start-home-overview.png` is an older candidate |
| 1 | Welcome | Four connection choices and hardware check, with no secrets; label the actual connection status | Recapture required for the Tester renderer |
| 1 | Chat | Selected agent, empty or sample conversation, composer and execution mode | `03-chat-conversation-ready.png` is an older candidate |
| 1 | Chat approval | An exact review using safe sample data, before approval; show both the request and confirmation control | New capture |
| 1 | Models setup | One connection form with secret fields empty, followed by an Install review before confirmation | New capture |
| 1 | Speech | Synthesize form and Check request; separate operation and finished audio in Media if safe sample output exists | New capture |
| 1 | Projects | Project bin, one sample clip on timeline, and preflight; finished output in Deliverables as a separate frame | `07-projects-timeline-add-menu.png` only illustrates the older empty Add menu |
| 2 | Canvas | Conversation with side canvas and a full Canvas with a safe note or sample nodes | `03-chat-side-canvas.png` is an older candidate |
| 2 | Work | Active operation detail and cancellation review, with no cancellation submitted for the figure | New capture |
| 2 | Media | Library search, selected item and Player; a separate Lineage view if a suitable artifact exists | New capture |
| 2 | Models | Engines card with qualification and installed state; Load review with the checkbox unchecked | New capture |
| 2 | Operations | Overview and Observe using sanitized sample data | New capture |
| 2 | API and Settings | Documentation search, empty Clients panel, Appearance themes and runtime-update idle panel | New capture; never include a token or secret |
| 3 | Window variations | Collapsed sidebar, narrow navigation, selected theme and reduced motion | New capture |
| 3 | Errors and empty states | Only when the state teaches a specific recovery path; capture it separately from the normal screen | New capture |
| 3 | Development additions | Page help, Find agent, New agent, Change model, Load when needed, and Choose from Media | Capture only after deciding which build the published manual covers |

## Capture and review

1. Identify the build, date, window size, installed components, and relevant page state for each image. The standard full-window target is 1440×900; use a tighter crop when a control is otherwise unreadable. Capture a narrow window separately where responsive navigation matters.
2. Use sample projects, prompts, media, agent names, and operations. Keep credentials, tokens, real private messages, personal paths, and unrelated application data out of images. For a review state, keep the effect unsubmitted unless the finished result is the subject.
3. Check the image against the source and written page: labels, selected route, model or engine, status, and whether a control is disabled. Mark historical images as such rather than silently reusing them.
4. Inspect crops at reading size for legibility and accidental sensitive data. Write a caption that explains what the reader should notice and does not imply that an optional engine is installed or a job succeeded unless the image shows it.
5. Attach figures to the relevant chapter only after this review. Keep the uncropped original and build/state notes with the candidate so later changes can be checked.
