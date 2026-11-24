# Media controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/media/library

File: `src/agent_rocko/ui/app.js`

### `renderMediaLibrary` · line 5429

**Buttons**

- Inspect storage
- Inspect imports
- Clear interrupted imports
- Preview
- Copy ID
- Save changes
- Clear search
- Refresh
- Apply filters
- Clear
- Select visible page items
- Clear selection
- Apply reviewed batch
- Cancel review
- Previous page
- Next page

**Headings**

- Storage cleanup
- Interrupted imports
- File safety
- Organization
- Source and technical details
- Media Library
- Library details
- Loading this page...
- The Media Library is unavailable.
- Artifacts
- Export options

**Accessible names**

- Storage category
- Selected item details
- Library presentation
- Media items

**Client calls**

- validateImage
- verify
- deleteArtifact
- exportBundle
- retentionPreview
- retentionApply
- storageCategories
- stagingPreview
- stagingClear
- previewCuration
- applyCuration
- nativeContentPath
- readTextPreview
- readDetail
- readMediaPage

## #/media/player

File: `src/agent_rocko/ui/app.js`

### `renderMediaPlayer` · line 7127

**Buttons**

- Previous
- Next
- Play
- Stop
- Picture in picture
- Unload media
- Load media
- Try again
- Open Library
- Retry

**Headings**

- Identity and provenance
- Organization
- Provenance and technical metadata
- Media Player
- Choose an artifact in Library
- Reading the selected artifact...
- The selected artifact is unavailable.

**Client calls**

- readAudioPeaks
- nativeContentPath
- readTextPreview
- readDetail

## #/media/lineage

File: `src/agent_rocko/ui/app.js`

### `renderMediaLineage` · line 7733

**Buttons**

- Open Library
- Retry
- Back

**Headings**

- Artifact Lineage
- Choose an artifact in Library
- Reading exact lineage facts...
- Lineage is unavailable for this artifact.
- Direct recorded parents
- Inputs of producing operation
- Recorded production context
- Provenance and metadata

**Client calls**

- readDetail
