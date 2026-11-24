# Media

> This chapter describes Media in the development build as of 2026-10-30, read from the source. Nothing was run. The packaged Tester copy differs in places (chapter 15 lists the differences), and the app is under construction, so labels can change. Source details appear under each page.

> **In plain words.** Media is the library of everything saved. Every file has an ID, so it can always be found again. Use Library to search, Player to open, Sources to see where it came from.

Media is the library for everything Rocko makes, imports, or renders. The eyebrow is "ARTIFACTS". Chat, Create, and Projects all point here when they hand you a file. They do not keep private copies as the identity of the work. The section description is "One library and player for media created anywhere in Rocko." The three tabs are Library, Player, and **Sources** (the route is still `#/media/lineage`).

## The artifact id

An artifact id looks like `sha256:` plus 64 hex characters. `artifact-client.js` is the shared identity Chat, Create, Media, and Projects use. A chip in Chat, and Soundtrack Composer's **Open audio**, call `navigate` with that id. The call is described in chapter 01. The hash becomes `#/media/player` or `#/media/lineage` (the Sources tab). The id stays in memory for this window. Pasting the hash alone does not select the artifact.

## Library

> **In plain words.** Every saved file in one place: things you generated, imported or rendered. **Use it to:** search, filter, organize, import, and open an item. **Next:** Player to play a file, Sources to see where it came from.

Route: `#/media/library`
Section: Create / Media
Renderer: `app.js` · `renderMediaLibrary`
Opened from: the sidebar; artifact chips and **Open in Media** buttons (for example in Projects → Deliverables, or Home's **Pick up your work**)

### What this page is for

Find every generated, imported, and rendered item. Grid or list, search, filters, collections, and a stable artifact identity. The navigation title is "Your saved media and files". Its description says to search or filter saved outputs, import media, and open an item to inspect or play it, and that file IDs remain available in technical details.

This page also contains the hosted image and video panel, storage cleanup, the speech cache, host storage, and artifact budget panels, all inside one closed **Library tools · imports, storage and cleanup** disclosure at the bottom of the file list. They are part of Media Library, rather than a separate Settings tab.

### What you see

The toolbar, then a Filters disclosure, then the page. While the first page is loading and nothing is drawn yet, the heading is "Loading this page...". If that read fails, the heading is "The Media Library is unavailable." An empty library with no search and no family filter says "No artifacts have been registered yet." A search or filter that matches nothing says "No media matches. Try a different search or clear the filters." The catalog's accessible name is "Media items". With no selection the inspector says "Select one item" and "Select an item to see its details. Media loads only when you choose Preview." If the selected id is not on this page: "Selection is outside this page".

The header panel has the kicker "YOUR MEDIA", the heading "Media Library", and the line "Newest first. Browse and organize your media." Its **Library details** disclosure lists Collection ("All artifacts", or "Organization index" when a tag, collection, or pin filter is active), Items on this page, Inventory revision (or "Waiting"), Organization revision ("Not filtered" when no organization filter is active), and Continuation ("More available" or "Page tail reached").

The left column is headed "Files" (kicker "CURRENT PAGE") and carries the line "<n> items on page <k>. <order>." where the order is Newest first, Oldest first, By filename, or Largest first, following the Sort menu. It holds, top to bottom: the **Batch organize (N selected)** disclosure, the item cards, the page buttons, and last the closed **Library tools · imports, storage and cleanup** disclosure. That disclosure contains the **Hosted image & video** panel, Storage cleanup, Saved media budgets, Speech temporary files, and Desktop browser cache. The inspector is on the right. If a page read fails, the error (or "The requested Media page could not be read.") appears above the list. If the inventory or your organization changed under you the page says "The artifact inventory or caller-scoped organization changed. Refresh to return to a current first page."

Each card has a **Select** checkbox (accessible name "Select <title> for batch organization", disabled while a batch action loads) and a button that selects the item. The button shows a type icon (images and videos try a small thumbnail in its place; see "Media thumbnails" in chapter 15), the title, a plain type label, "<size> · <who made it>", and the creation time. The title falls back to a type and date such as "Image · Oct 30, 3:12 PM" when no readable name is saved. The selected card is pressed. The page buttons are **Previous page**, "Page <n>", and **Next page**.

The page heading is "Media Library". Other headings include Files, Storage cleanup, Interrupted imports, File safety, Organization, Source and technical details, Library details, and Export options.

Host storage is part of the Library tools disclosure on this page, not on a Settings tab.

| Panel | Heading | Controls |
| --- | --- | --- |
| Host storage | Desktop browser cache | **Review cache cleanup**, **Clear browser cache** |
| Artifact budget | Saved media budgets | **Inspect budgets**, **Save budgets** |
| Speech cache | Speech temporary files | **Review caches**, **Clear reviewed files** |

**Review cache cleanup** checks the desktop browser cache. The panel says cookies, sign-ins, settings, and local storage are preserved, and that the browser does not report reclaimable bytes. **Clear browser cache** stays hidden until the review says it is ready, then asks "Clear the desktop browser's cached web files? Sign-ins and settings are kept." Afterward: "Browser cache cleared. Site data preserved." If the host cannot do it: "Available in the updated Windows desktop host."

**Review caches** inspects speech temporary files while the Speech runtime is stopped. The panel says models, voices, jobs, settings, and logs are kept. **Clear reviewed files** stays hidden when the review finds zero files. The confirm line is "Remove only these reviewed Speech temporary files?" The request sends `confirmation: clear-speech-cache:` plus the review id.

On a selected library item, File safety offers **Check image** or **Verify integrity**. The note says deletion is blocked while saved references protect the file. **Delete file** stays disabled until you check "Confirm permanent deletion". The request confirmation is `delete:` plus the artifact id. Success is a removed file. If it is already gone: "The artifact was not deleted because it is no longer present." **Copy ID** copies the id, or says "Clipboard unavailable. Copy the ID shown above."

### Controls

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Search | Filters the page. Max 512 characters. Enter searches. Escape clears. A full `sha256:` id makes the button read **Open ID** and opens the player instead of searching | — |
| Search / Open ID | Runs the search, or opens `#/media/player` when the box is an exact artifact id. The title is "Search the whole library, or open a full artifact ID." | — |
| Media family | All types, Images, Video, Audio, Text, Data, Other. Changing it restarts the page | — |
| Sort | Newest (default), Oldest, Name, Largest | — |
| Grid / List | Presentation only. Accessible name "Library presentation". Default is Grid. Does not refetch | — |
| Clear search | Clears the query and returns the family to All types | Disabled when the query is empty and the family is already All types |
| Refresh | Rereads page 0. Marks itself busy while loading | The click is ignored while loading |
| Filters | Disclosure. The summary reads "Filters · Active" when a server or extra filter is set, otherwise "Filters" | — |
| Source | Placeholder "e.g. comfyui" | Applied with Apply filters. Disabled state of Apply follows the loading flag |
| Source folder | "Exact folder or its descendants" | Same |
| Filename starts with | Case-sensitive prefix | Same |
| Comfy prompt ID | Exact prompt ID | Same |
| Created since | A datetime. The input allows 1970-01-01 through 2255-01-01 | Same. Apply filters refuses the page read if this field is invalid |
| Exact tag | Placeholder "Any tag". Max 128 | Same |
| Exact collection | Placeholder "Any collection". Max 128 | Same |
| Pin state | Any, Pinned, or Curated, not pinned | Same |
| Apply filters | Writes the draft onto the library and rereads. The help reads "Filter the whole saved library. Folder and prompt filters use retained Comfy provenance; temporary worker files are not included." | Disabled while the page is loading |
| Clear | Clears source, folder, prefix, prompt id, since, tag, collection, and pin | Disabled while loading, and when every extra filter is already empty |
| Add on Canvas | Opens `#/chat/canvas`. It sits in the inspector on the Library page and in the header on Player and Sources | Shown when an artifact is selected |
| Use in Video Editor | Opens `#/projects/video`. Placed like Add on Canvas | Shown when an artifact is selected |

Switching between Library, Player, and Sources is done with the three tabs; the pages no longer draw their own Open Library, Open Player, or Open Lineage buttons (the Open Library button on the empty Player and Sources pages remains). Storage cleanup, batch organize, and the item inspector use the same renderer. Page size stays `MEDIA_PAGE_LIMIT` (24).

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Inspect storage | Reads storage categories: bytes, item count, unreferenced bytes, protected bytes | Disabled while a cleanup action is loading |
| Older than (days) / Category target (GB) / Category | Limits for the next cleanup preview. Categories: All library media, Images, Audio and Speech, Video, Browser screenshots, Export bundles. Editing them clears the preview | Disabled while loading |
| Preview cleanup | Finds unreferenced items. Pinned items and anything used by a project, run, or canvas are never selected. Nothing is deleted yet | Disabled while loading. Empty result: "No unreferenced items match these limits." |
| Delete N items | Confirms `Delete N unreferenced item(s), freeing <bytes>? This cannot be undone.` Then applies that reviewed list | Shown only after a preview lists candidates. Disabled while loading |
| Inspect imports | Reviews interrupted imports. Active transfers and saved media are preserved | Disabled while loading |
| Clear interrupted imports | Confirms `Clear N interrupted imports and free <bytes>?` | Shown only when the review has candidates. Disabled while loading |
| Select visible page items | Adds this page's items to the batch, up to 64 | Disabled while the batch is loading, or when the page is empty |
| Clear selection | Clears the batch and its review | Disabled while loading, or when nothing is selected |
| Export selected | Bundles the selection into one ZIP. Originals stay. Archive name max 120. Export limit 1–10240 MiB, default 500 | Disabled while an archive action is loading, or when nothing is selected |
| Review exact batch | Checks current revisions. The note says it does not save. Busy label "Working…" | Disabled while loading, or when nothing is selected |
| Apply reviewed batch | Writes the reviewed tags, collections, notes, and pin | Disabled while loading, or until the review exists. Editing the fields disables it again |
| Cancel review | Aborts the in-flight batch review | Shown while that review is in progress |
| Previous page / Next page | Moves within the library. Next uses the server's next artifact id | Previous is disabled on the first page. Next is disabled when the page reports no further page. A click is ignored while loading |
| Preview / Close preview | Loads or closes the inspector preview. Oversize and unsupported kinds do not preview | Disabled for those kinds. Marked busy while the preview is loading |
| Review changes | Checks one item's tags, collections, notes, and pin. Busy label "Working…" | Disabled while that save is loading |
| Save changes | Writes the reviewed organization. Status "Ready to save" or "No changes" | Disabled while loading, or until Review changes has returned. Editing a field disables it again |

The cleanup note is "Find unreferenced library media and old export bundles by age or a total-size budget. Pinned items and anything used by a project, run or canvas are never selected. Preview first; nothing is deleted until you confirm." The preview form starts with **Category** (accessible name "Storage category"): All library media, Images, Audio and Speech, Video, Browser screenshots, or Export bundles; then Older than (days) and Category target (GB). Changing the category clears the earlier preview and results. The candidate list is shown 20 at a time as "Candidates <first>–<last> of <total>" with **Previous candidates** and **Next candidates** (hidden when everything fits on one page); each row reads "<title> · <size> · <created> · older than limit" (or "over budget") and its tooltip is "Artifact ID: <id>". The preview summary reads "<n> item(s) · <bytes> to free · library <bytes> → <bytes>" and "<n> in use or pinned, <m> kept for derived media." Older than (days) starts at 30 and steps by 1, and Category target (GB) starts blank and steps by 0.1. Both accept 0 and up. **Preview cleanup** reads "Checking…" while it runs and the delete button reads "Deleting…". The note under the fields says "Targets apply to this cleanup preview. They do not impose a write quota or delete generated output automatically." When the preview cannot reach the target it says "The library will remain above budget after this batch; preview again after cleanup." or "Items still in use keep the library above this budget." The interrupted imports disclosure says "Recover temporary space left by interrupted imports. Active transfers and saved media are preserved." and shows "Checking import ownership…" or "Clearing reviewed imports…" while it works. After a delete: "Storage cleanup deleted N item(s) (<bytes>)." A truncated preview says "Only the first 1,000 matches are listed; run cleanup again afterwards." A failed cleanup says "Storage cleanup failed." The batch panel is "Batch organize (N selected)" and says it replaces tags, collections, notes, and pin settings on up to 64 artifacts.

**Search library** is the label of the search box. Its placeholder is "Name, type, source or job".

#### Item inspector

The inspector is labelled "Selected item details". With nothing selected it has the kicker "ITEM DETAILS", the heading "Select one item", and the line "Select an item to see its details. Media loads only when you choose Preview." If an artifact was chosen elsewhere (for example in Chat) and is not on this page, the heading is "Selection is outside this page", the line is "Your selection is shared with Player and Lineage. Select an item on this page to inspect it here.", and **Add on Canvas** and **Use in Video Editor** are shown.

With an item selected the kicker is "SELECTED ITEM" and the heading is the item's title. **Preview** (or **Close preview**) sits beside it and is disabled for oversize and unsupported kinds. A text preview stops after the first 64 KiB, and a cut one says "Preview stops after the first 64 KiB." Before a preview is requested the area says "Preview loads only when you ask for it.", for an item over 64 MiB "This item is larger than the 64 MiB Library preview boundary.", and for an unsupported format "This format stays metadata-only in the Library." While loading it says "Loading bounded preview...", and a failure shows "Preview could not be loaded." (or the service's message) as a short status message and returns the area to "Preview loads only when you ask for it." The details load next ("Loading item details..."; a failure reads "Artifact detail is unavailable.") and sit in a closed **File details and IDs** disclosure listing Type, Size, Created, "Created by", Operation ("None" when absent), Job ("None"), and Parent artifacts (a count), followed by the artifact id and **Copy ID** ("Item ID copied." on success). **File safety** says "Check the image header and saved fingerprint. Deletion is blocked while saved references protect this file." for images, and "Verify checks the file against its saved fingerprint. Deletion is blocked while saved references protect this file." for everything else. The button reads "Verifying…" while it runs, and a "Integrity verified" chip appears after a good check. **Delete file** reads "Deleting…" while it runs, and a failure reads "Artifact action failed." unless the service gave a message. Short status messages confirm the outcome: "Image header and saved-file integrity verified." or "Artifact bytes and manifest integrity verified." after a check, "Unreferenced artifact deleted from the shared store." after a delete, "Artifact organization saved." after saving organization, and "Curation was already applied." or "Batch organization was already applied." when the same change had been saved before. A page link that has gone stale says "That Media Library page is no longer available. Refresh from the first page." and a player that cannot start says "The browser could not start playback."

#### Organization

With an item selected and its details read, the Organization section says "Tags, collections, notes and pins are saved for your account. Review your changes before saving." It shows chips for Pinned, each tag, and "Collection: <name>", or "You haven't organized this item yet.", then the notes. The editor has **Tags (one per line)** (up to 64 tags), **Collections (one per line)** (up to 32), **Notes** (up to 4,096 characters), and the checkbox "Pin to keep during cleanup". Each tag or collection is at most 128 characters. **Review changes** and **Save changes** work as in the table above, and the status chip beside them reads "Ready to save" or "No changes". Errors read "Curation request failed." unless the service gave a message. "Source and technical details" is a disclosure with the item's provenance and metadata as JSON.

#### Batch organize

The batch disclosure's note is "Replace your tags, collections, notes, and pin settings on up to 64 selected artifacts. Review checks current revisions without saving changes." Its fields are **Replacement tags (one per line)**, **Replacement collections (one per line)**, **Replacement notes** (4,096 characters), and the checkbox "Pin every selected artifact". After a review the chip reads "<n>/<m> changes reviewed". While reviewing, a progress line and **Cancel review** appear. Errors read "Batch organization failed." unless the service gave a message. **Export selected (<n>)** has the title "Bundle the selected items into one ZIP you can download. Originals are unchanged." and reads "Exporting…" while it runs. The **Export options** disclosure has **Archive name** (placeholder "Automatic name", up to 120 characters) and **Export limit (MiB)** (1 to 10,240, starting at 500), with the note "Maximum total size of the selected originals: 1–10,240 MiB. Default: 500 MiB." A finished export shows **Download <file name>** and "<n> item(s) · <size>". A failed export reads "Export failed." unless the service gave a message. **Select visible page items** stops at 64.

#### Hosted image & video

The disclosure **Hosted image & video** is closed at first and only reads anything once opened. It says "Generate with a saved OpenAI or xAI API key. Provider charges are separate from CLI subscriptions. Outputs are saved to the Media Library." A CLI subscription is not accepted here. The fields are:

| Field | Choices and limits |
| --- | --- |
| Provider | OpenAI or xAI Imagine |
| Media type | Image or Video |
| Model | Image: OpenAI gpt-image-2 (default), gpt-image-1.5, gpt-image-1, gpt-image-1-mini; xAI grok-imagine-image-2.0 (default), grok-imagine-image-quality, grok-imagine-image. Video: xAI grok-imagine-video (default), grok-imagine-video-1.5. OpenAI video is not available |
| Mode | Image: generate, edit. Video: generate, image to video, reference to video, edit, extend. grok-imagine-video-1.5 offers generate, image to video, and reference to video only |
| API key | A saved key for the chosen provider, by nickname. Only keys saved under the provider name `openai` or `xai` are listed, so a key saved under another provider name does not appear |
| Prompt | Up to 8,000 characters, required |
| Source artifact IDs | Shown for every mode except generate. One saved artifact id per line, at most 1,200 characters. **Use selected media** adds the library selection |
| Settings | Images (1–4, default 1), Size, Quality, Format (OpenAI); Images, Aspect ratio, Resolution (xAI image); Aspect ratio, Resolution, Duration (seconds) (video). Choices and defaults come from the service: OpenAI size starts at 1024x1024, quality auto, format png; xAI image aspect starts at 16:9 and resolution 1k; video aspect 16:9, resolution 720p (480p, 720p, 1080p, with 1080p needing grok-imagine-video-1.5), duration 5 (1–15). Extend duration is 2–10 (default 6) and reference-to-video duration is 1–10 (default 5). A video edit has no settings |
| Wait limit (seconds) | 60 to 3,600, starting at 1,200 |
| Allow provider charges for this request | Must be ticked or generation says "Allow provider charges before generating." |

The source help reads "One saved artifact ID per line. Select media in the library, then add it here." For video edit it reads "One MP4, up to 8.7 seconds. Output keeps source size, up to 720p." and for extend "One MP4, 2–15 seconds. Duration adds to its end; source size is kept, up to 720p." Source counts are checked: image edit takes 1 to 16 (OpenAI) or 1 to 3 (xAI) images, video edit and extend and image to video take exactly one, and reference to video takes 1 to 7. Limits: 64 MiB per image, 1 GiB per video, and 256 MiB of inputs in total.

The status line reads "Hosted job supervision is unavailable.", "Save a <provider> API key in Models → Connections, using <base URL>, then refresh this panel." (the source still says Connections; the tab is labelled **Saved connections**) when no key exists, or "Ready. Review the settings and allow provider charges before generating." An empty prompt says "Enter a prompt." **Generate** is disabled until a key and model exist, and says "Submitting once. Waiting for job confirmation…" while it sends; a retry of unchanged settings reuses the same request key so a lost reply is not charged twice. After a successful submit the charge tick clears and the button reads **Generate again**. **Refresh keys & jobs** rereads the provider list and jobs. If the provider cannot do the chosen media type the line shows the service's reason or "This provider does not support the selected media type." and **Generate** is disabled. A reply with no operation id says "Submission not confirmed. Retry unchanged settings to check the same request." and a failed call with no message says "Request not confirmed. Refresh before trying again."

Jobs (at most 64, newest first, "No hosted jobs yet." when empty) show "<provider> · <model>", "<phase or state> · <message>", the operation id, "Provider request: <id>", "<n> saved output(s) in the Media Library.", and, if cleanup was interrupted, "Provider input cleanup was interrupted; uploaded inputs have a one-hour expiry." An active job (queued, running, or importing) offers **Cancel waiting**, which only stops local waiting and import, because submitted provider work may still run and incur charges. A finished job offers **Retry saved import** or **Resume provider check** when applicable, and **Remove job**, which first asks "Remove this job's working files and history? Saved media stays in the library. Provider work already submitted may still run and incur charges." and then says "Job removed. Saved media preserved." While any job is active and the panel is open and visible, it refreshes every two seconds; closing the disclosure stops the reads.

Client methods in that function: `readMediaPage`, `readDetail`, `readTextPreview`, `nativeContentPath`, `validateImage`, `verify`, `deleteArtifact`, `exportBundle`, `retentionPreview`, `retentionApply`, `storageCategories`, `stagingPreview`, `stagingClear`, `previewCuration`, `applyCuration`. Deleting an artifact is a real effect. The confirm checkbox is quoted above.

### What happens next

A selected item opens in the Player. The Sources tab opens from the item when the control says so. Cleanup of the browser cache stays on this page.

### Requires

The library opens when it is empty. Speech cache details require the speech components only for the cache contents, not for the page.

### Source read

- `app.js` · `renderMediaLibrary` (the storage panels are drawn inside the closed Library tools disclosure)
- `media-library-controls.js`, `media-library-view-model.js`, `media-thumbnails.js`, `ui-presentation.js`
- `hosted-media-panel.js`, `host-storage-panel.js`, and the speech-cache and artifact-budget constructors the function names
- `artifact-client.js`

## Player

> **In plain words.** Play or look at one file: audio, video, an image, or text. **Use it to:** preview a file and check its details. Previews load only when you ask. **Next:** send it to your canvas or a video project, or open Sources.

Route: `#/media/player`
Section: Create / Media
Renderer: `app.js` · `renderMediaPlayer`
Opened from: Library; Chat artifact chips; Create actions such as Open audio

### What this page is for

Play and inspect one item: image, audio, video, waveform, and captions, plus technical metadata. The navigation title is "Play and inspect a file". Its description says to choose saved media to play it and inspect its sources, and to use editing or project links when you want to create a new version.

### What you see

The header has the kicker "AUDIO · VIDEO · IMAGES", the heading "Media Player", and the line "Play, download, or send media to your canvas or video project." Headings from the renderer: Media Player, File information and sources, Organization, Sources and technical details. With no id the heading is "Choose an artifact in Library", the line is "The shared selection follows you from Library to Player and Lineage.", and **Open Library** is offered. While reading: "Reading the selected artifact...". On failure: "The selected artifact is unavailable." with the error (or "Artifact detail could not be read.") and **Retry**.

The stage has the kicker "SHARED PLAYER", the item's title, and a download link. The link reads "Download video", "Download audio", or "Download image" for those families and "Download file" for anything else; its accessible name is "Download <title>". The saved name is `artifact-` plus the first 16 hex characters of the hash and the file extension for a known type. The right-hand panel has the kicker "ARTIFACT DETAILS", the heading "File information and sources", the rows Type (a plain label), Size, Created, "Created by", Operation ("None" when absent), Job ("None"), and Parents (a count), and then the artifact id. Under Organization it shows chips for Pinned, each tag, and "Collection: <name>", or "No caller-scoped organization is set.", and then any notes. "Sources and technical details" is a closed disclosure with the media type, producer, provenance, and metadata as JSON.

Previous and Next walk the ids from the library page you came from. They do not search the whole library. Audio can show a waveform. The image viewer is named "Image viewer. Drag to pan, scroll to zoom; arrow keys pan, Home resets." Dragging with the primary pointer pans. The scroll wheel zooms between 0.1 and 10, multiplying by 1.15 each step. The **Zoom in** and **Zoom out** buttons use a step of 1.25 within the same limits. **Rotate** turns the image another 90 degrees each press. Arrow keys move the image 30 pixels. Double-click and Home return it to fit. The image toolbar also provides the zoom controls listed below.

### Controls

Before you press **Load preview** (**Show contents** for text), the stage says "Load the preview when you’re ready to view or play it" (for text: "Show a text preview without downloading the whole file."). An unsupported format says "This format can be downloaded but cannot be previewed here." and the button stays disabled. Image, audio, and video load as native media. Text loads a preview ("Loading a text preview…" while it reads) and stops after the first 64 KiB, saying "Preview stops after the first 64 KiB." when it was cut. A failed text read says "The text preview could not be loaded." (or the service's message) and a failed open says "This media could not be opened."; both offer **Try again**. A decode failure says "The browser could not decode this artifact. Metadata remains available."

| Control | What it changes | When it is unavailable |
| --- | --- | --- |
| Previous / Next | Opens the neighboring id in `uiState.media.pageArtifactIds`. A click also stops playback | Disabled when that list has no neighbor. A click is ignored while the detail read is loading |
| Load preview / Show contents | Image, audio, and video draw immediately. Text reads `readTextPreview` and the button is labelled Show contents | Disabled for an unsupported format. Ignored unless the detail is ready |
| Unload media | Releases the loaded bytes and returns the stage to the activation line | — |
| Play / Pause / Stop | Audio and video only. The button reads Play, Pause, or "Starting..." | Not drawn for images or text |
| Loop off / Loop on | Toggles loop on the loaded element | Audio and video only |
| Playback speed | 0.25×, 0.5×, 0.75×, 1×, 1.25×, 1.5×, 2× | Audio and video only |
| Fit, 100%, Zoom out, Zoom in, Rotate, Reset | Image view only. Zoom stays between 0.1× and 10× | Not drawn for other kinds |
| Previous frame / Next frame | Steps one frame, using the saved fps (limited to 1–240) or 30 when none is saved, and pauses | Video only |
| Picture in picture | Enters or leaves picture-in-picture | Disabled when this browser has no picture-in-picture. The title is "Picture-in-picture is unavailable in this browser." |
| Load waveform / Refresh waveform | Reads `readAudioPeaks`. Busy label "Reading waveform…". While it reads the stage says "Loading the waveform…"; a failure says "Waveform analysis failed." unless the service gave a message. The drawn waveform is named "<seconds> second audio waveform" | Audio only. Disabled while that read is loading |
| Download | A link to the file. The name uses the first 16 hex characters of the hash | — |
| Retry | Repeats the selected artifact's detail read | Shown when that read fails |
| Try again | Repeats **Load preview** after an error | Shown with the error |
| Open Library | Returns to `#/media/library` | — |

Reads: `readDetail`, `readTextPreview`, `nativeContentPath`, `readAudioPeaks`.

### What happens next

Sources for the same id (the Sources tab). Create → Audio Edit & Finish when the item is audio and you choose to edit. The editor saves a new artifact. This player keeps the one you opened.

### Requires

An artifact id. The missing-id line and the unavailable line are quoted above.

### Source read

- `app.js` · `renderMediaPlayer`
- `media-library-controls.js` · `installImageNavigation`
- `ui-presentation.js` (type and producer labels)

## Sources (Lineage)

> **In plain words.** Shows where a file came from (the tab is called Sources). **Use it to:** see which files and jobs produced it, and what it produced. Only recorded relationships are shown; none are guessed. **Next:** back to Library.

Route: `#/media/lineage`
Section: Create / Media
Renderer: `app.js` · `renderMediaLineage`
Opened from: the **Sources** tab (labelled Lineage in the Tester), with an artifact id

### What this page is for

Exact manifest parents, and the producer, operation, job, and provenance facts recorded for this artifact. The view shows those facts. It does not invent a parent relationship that the manifest does not contain. The navigation title is "Where a file came from". Its description says to inspect source files, producing jobs and related outputs, and that the view explains the saved links without regenerating the media.

### What you see

The header has the kicker "RECORDED SOURCES", the heading "Artifact Lineage", and the line "See what this file was made from." With no id the heading is "Choose an artifact in Library", the line is "Lineage starts from the same artifact selected for the shared Player.", and **Open Library** is offered. While reading: "Loading source history…". On failure: "Lineage is unavailable for this artifact." with the error (or "Artifact detail could not be read.") and **Retry**.

The left panel has the kicker "CURRENT ARTIFACT", the item's title, **Back**, and the artifact id. Each direct parent is a button with a "PARENT" mark and the parent id. A notice at the bottom of that panel says "Only direct sources and saved production inputs are shown. Open a source to follow its own history." The right panel has the kicker "REPRODUCIBILITY FACTS", the heading "Recorded production context", the rows Type (a plain label), Size, Created, "Created by", Operation ("None recorded" when absent), and Job ("None recorded"), and a closed "Sources and file details" disclosure with the media type, producer, provenance, and metadata as JSON. Regions when facts exist: Direct recorded parents, Inputs of producing operation, Recorded production context. Parents are the ones the manifest records.

### Controls

**Open Library** (shown when no artifact is chosen) goes to `#/media/library`. **Retry** repeats `readDetail` after "Lineage is unavailable for this artifact." **Back** is disabled until you have opened a parent from this view. It returns to the artifact you came from, inside this same lineage page.

A parent row is a button. Choosing it pushes the current id (the stack keeps 64) and reads that parent here. With no recorded parents the line is "No direct parents are recorded in this manifest." Operation inputs, when present, are labeled "Inputs of producing operation" and the page says "These are saved inputs of the operation recorded on this artifact. They are not per-output parents; identical files can be shared by later operations." Each input is a button reading "Node <id> / <input name>" with the artifact id; choosing it opens that artifact here and pushes the current one on the same 64-entry back stack. Twenty bindings show at a time with "Bindings <first>-<last> of <total>" and **Previous input bindings** / **Next input bindings**. Two other states are possible: "This older operation has no saved input-binding evidence." and "The saved operation records no library input bindings." If those inputs cannot be read: "Operation inputs are unavailable: the saved operation may be missing, inaccessible, or inconsistent. Manifest parents remain shown above."

### What happens next

Stay on Sources to walk parents. Use the Player or Library tab when you want the shared player or the grid. Create → Audio Edit & Finish still saves a new artifact. It does not rewrite this manifest.

### Requires

An artifact with a manifest. The empty-parent line above is a normal empty state, not a missing graph.

### Source read

- `app.js` · `renderMediaLineage`
- `artifact-client.js`

## Figures worth capturing

- Library in grid layout, empty, with the storage panels scrolled into view so "Desktop browser cache" is readable. A second frame in list layout with three artifacts of different families (image, audio, video) and the filter row visible.
- Player on one image and one audio file with the waveform in frame. Keep the artifact id visible in the chrome if the UI shows it.
- Sources for an artifact that has one real parent, the parent id fully visible. A companion frame of an artifact with no parents, using the empty copy from the renderer.
- The jump from Chat's artifact chip to the Player, as two frames with the same id circled in both. Useful in the Chat chapter as well.

Leave cache paths and hostnames out of the crop if they identify a machine.
