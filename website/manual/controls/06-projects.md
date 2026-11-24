# Projects controls

String literals harvested from the renderer functions on 2026-10-20.
A label here is a control, heading, field, or option the source writes into the page.
Labels built only from variables are absent; jump to the listed line to see those.
Client calls are method names used inside the same function span.

## #/projects/all

File: `src/agent_rocko/ui/project-workspaces.js`

### `createAllProjectsRenderer` · line 2510

**Buttons**

- Try again
- Open editor

**Fields**

- Project name

**Headings**

- Details

**Client calls**

- projectCapabilities
- listProjects
- projectAction
- makeIdentity
- notify
- panel
- inspectDonorProject
- navigate

## #/projects/video

File: `src/agent_rocko/ui/project-workspaces.js`

### `createVideoEditorRenderer` · line 3100

**Buttons**

- Try again
- Relink media
- All projects
- Refresh
- Detach editor
- Add to project
- Library
- Import
- Previous
- Next
- Add to timeline
- At playhead
- Render controls
- Open in Media
- Timeline history
- Fit
- Prepare clip changes
- Seek to clip
- Review clip removal
- Apply command
- Clear saved record
- Stop upload
- Discard upload
- Import saved SRT
- Prepare Speech clip
- Remove
- Create editable project
- Edit output
- Stop check
- Render project
- Refresh render
- Read render events
- Recover
- Cancel
- Open video
- Preview in editor

**Fields**

- Playhead
- Timeline zoom
- Track
- Blend mode
- Command
- Exact command JSON
- Media file
- SRT text
- Text track
- Start offset (seconds)
- Existing text clips
- Saved SRT artifact ID
- Audio track
- Production title
- New named project
- Duration (seconds)
- Narration (optional)
- Render ID

**Headings**

- Project details
- Details
- Selected media
- Artifact ID
- Project media
- Timeline
- + Add
- Expert command JSON
- Import a media file
- Supported formats
- Subtitle placement
- Import SRT subtitles
- Place Speech audio
- Render status
- Failure code
- Technical details

**Accessible names**

- Sort project media
- Preview mode
- Timeline editing
- Timeline edit mode
- Add to timeline
- Blend mode
- Render ID

**Client calls**

- loadProject
- projectCapabilities
- timelineCapabilities
- renderContract
- previewTimeline
- applyTimeline
- makeIdentity
- notify
- projectAction
- reportError
- renderPreflight
- analyzeRender
- renderAction
- nativeContentPath
- beatMarkers
- readAudioPeaks
- panel
- invoke
- timelineAction
- transcriptionAction
- productionPreview
- selectedArtifactId
- navigate
- setSelectedArtifactId
- timelineEvents
- probeEncoders
- renderEvents

## #/projects/video tools

File: `src/agent_rocko/ui/vme-beat-tools.js`

### `createBeatToolsPanel` · line 224

**Fields**

- Beat source
- BPM
- Offset (s)
- Beats per bar
- Beats
- Every
- Min. strength
- Timing shift (s)
- Limit
- Montage clip (s)
- Layer

**Headings**

- Beat tools

## #/projects/video tools

File: `src/agent_rocko/ui/vme-speech-panel.js`

### `createTimelineSpeechPanel` · line 45

**Buttons**

- Load model options
- Save as project defaults
- Review batch
- Saved batches
- Start batch
- Recover start
- Refresh status
- Stop batch
- Resume batch
- Retry failed
- Stop saved job
- Forget batch record
- New batch

**Fields**

- Text clips
- Text layer
- Speech model
- Additional overrides (JSON)
- Replace existing captions
- Batch time limit (seconds)

**Client calls**

- speechAction

## #/projects/video tools

File: `src/agent_rocko/ui/vme-text-style.js`

### `createTextStyleInspector` · line 175

**Buttons**

- Apply text
- Apply animation
- Clear animation

**Fields**

- Font
- Size
- Color
- Align
- Position
- Background box
- Box color
- Box opacity
- Outline
- Outline color
- Outline width
- Shadow
- Preset
- Direction
- Duration (s)
- Ease
- Text

**Headings**

- Text
- Animation

**Accessible names**

- Text clip
- Text style preview

## #/projects/video tools

File: `src/agent_rocko/ui/vme-curve-editor.js`

### `createClipCurveEditor` · line 72

**Buttons**

- button secondary

**Accessible names**

- Animated property

## #/projects/video tools

File: `src/agent_rocko/ui/vme-motion-presets.js`

### `createMotionPresetPanel` · line 143

**Buttons**

- Apply motion
- Clear motion
- Transform to selected
- Transform to layer

**Fields**

- Preset
- Direction
- Duration (s)
- Ease

**Headings**

- Motion

**Accessible names**

- Motion presets

## #/projects/video tools

File: `src/agent_rocko/ui/vme-json-studio.js`

### `createProjectJsonStudio` · line 99

**Accessible names**

- Project JSON draft
- Snippet category
- Search snippets
- Snippet

## #/projects/video tools

File: `src/agent_rocko/ui/vme-effect-clipboard.js`

### `createEffectClipboardRow` · line 62

**Buttons**

- Copy effects
- Paste effects

## #/projects/video tools

File: `src/agent_rocko/ui/vme-project-import.js`

### `createDonorProjectImport` · line 9

**Buttons**

- button secondary

**Fields**

- Project JSON
- New project name


### `createDonorRelinkPanel` · line 48

**Buttons**

- button secondary

**Fields**

- Duration required (seconds)

## #/projects/video tools

File: `src/agent_rocko/ui/vme-live-player.js`
Functions not found: createVmeLivePlayer
## #/projects/video tools

File: `src/agent_rocko/ui/vme-live-preview.js`

### `mountLivePreview` · line 65

**Accessible names**

- Live preview position

**Client calls**

- nativeContentPath

## #/projects/video inspectors

File: `src/agent_rocko/ui/project-workspaces.js`

### `createSubtitleTranscriptionInspector` · line 293

**Buttons**

- Stop waiting
- Edit settings

**Fields**

- Audio source
- Whisper size
- Language
- Task

**Headings**

- Create subtitles from audio

**Accessible names**

- Transcription audio source
- Subtitle Whisper size
- Subtitle language
- Subtitle transcription task


### `createLightFlashInspector` · line 393

**Buttons**

- Reload effects
- Prepare flash

**Fields**

- Flash instance
- Mode
- Color

**Headings**

- Light flash

**Accessible names**

- Flash instance
- Enable light flash
- Flash mode
- Flash color


### `createTextureEffectInspector` · line 634

**Buttons**

- Reload effects
- Prepare effect

**Fields**

- Effect

**Headings**

- Visual effects

**Accessible names**

- Visual effect
- Enable texture effect


### `createKeyColorInspector` · line 780

**Buttons**

- Reload color keys
- Prepare color key
- Prepare key removal

**Fields**

- Color-key instance
- Mode
- Key color

**Headings**

- Color key

**Accessible names**

- Color-key instance
- Key mode
- Key color
- Enable color key


### `createClipFadeInspector` · line 926

**Buttons**

- Reload fades
- Prepare fades

**Headings**

- Clip fades


### `createClipTransformInspector` · line 1025

**Buttons**

- Reload transform
- Prepare transform

**Fields**

- Clip fit

**Headings**

- Clip transform
- Size, anchor and crop

**Accessible names**

- Clip fit


### `createEffectAnimationInspector` · line 1164

**Buttons**

- Reload animation
- Add point
- Prepare animation
- Prepare remove animation

**Fields**

- Effect
- Animate
- Easing

**Headings**

- Effect animation

**Accessible names**

- Animated effect
- Animation parameter


### `createManualBeatInspector` · line 1305


### `createBackgroundBeatInspector` · line 1309


### `createBackgroundInspector` · line 1313

**Buttons**

- Reload background
- Prepare background

**Fields**

- Easing

**Headings**

- Background
- Opacity animation


### `createBeatInspector` · line 1440

**Buttons**

- Reload beat data
- Prepare binding removal

**Headings**

- Timing and response

**Accessible names**

- Enable beat binding


### `createTrackBeatInspector` · line 1688

**Buttons**

- Reload track events
- Prepare track events

**Headings**

- Track beat events

## #/projects/deliverables

File: `src/agent_rocko/ui/project-workspaces.js`

### `createDeliverablesRenderer` · line 5612

**Buttons**

- Try again
- Refresh
- Open all Media
- Open in Media

**Client calls**

- readPage
- panel
- navigate
- setSelectedArtifactId
