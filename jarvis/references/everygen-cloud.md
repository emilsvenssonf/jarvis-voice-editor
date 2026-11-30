# Reviewing edits made in Everygen's cloud editor

Everygen's connector has a timeline editor (`open_edit`, `trim_edit`, `edit_timeline`, `preview_edit`,
`export_edit`). Editing the timeline is free; rendering a video file costs credits (1 per preview, 1 for a final
export under 3 minutes, more for longer). Generated images, video, voice and music are priced separately. Tell
the user the expected credits before a round, and report what each call said it charged.

Before using it for a long horizontal talking-head video, mention that Everygen's own guide sends those to the
long-form toolkit (`references/local-toolkit.md`), which costs nothing per round.

## Uploading the footage

Everygen re-encodes any upload over 1 GiB down to 1080p at 30 fps, which ruins the final export. So:

1. `studio.py prep <file>` prints the file to upload: the original when it is under 1 GiB, otherwise a copy just
   under 1 GiB at the original size and frame rate (in `edits/_upload/`).
2. `prepare_generation_input_upload` with `curl: true` and the size `prep` printed, run its curl command with the
   path, then `complete_generation_input_upload`. If that answers "Failed to complete upload", call it again; it
   has gone through on a later try.
3. Check the stored size equals what you uploaded.

Only when `prep` answers `multipart` (too long to fit under 1 GiB at a decent bitrate): use
`sign_generation_input_upload_parts`, save the part URLs to a JSON file and run `studio.py put-parts`. Tell the
user the stored copy will be 1080p at 30 fps.

## The loop with this editor

- **First cut** (0 to 1 credit): `open_edit` with `fps` matching the footage; `transcribe_edit_clip` with
  `scope: source, takes: true`; one `trim_edit` `mode: remove` with `keep` (the last full read of each line) and
  `ranges` (dead air inside kept stretches). One range per gap: two ranges with a sliver between them leave a
  stray half-second clip. Lines read several times need a `dropLines` entry or the call is refused. Save the keep
  and ranges lists to `edits/SLUG/cut.json` so the cut can be rebuilt. `cut_and_caption` costs 3 credits per raw
  minute; use it only when captions are wanted from the start.
- **Review copy**: `preview_edit` (960x540, soft), `wait_for_generation` type video, then
  `studio.py add SLUG <videoUrl> --engine everygen --project <id> --revision <n> --fps <timeline fps>`. Tell the
  user previews are for timing and placement, not sharpness.
- **Notes map straight onto the timeline**: `t` is timeline seconds and `frame` a timeline frame.
- **Approved**: `export_edit`, then download the file next to the footage.

## Things that save time

- `read_edit` returns the whole transcript every time and is very large. Read once, then address elements by the
  indexes the write calls return, and pass `range` when you must read again.
- Check changed moments with `view_edit_frame` (free) before paying for a preview.
- Zoom: replace `/elements/N/scaleX` and `/scaleY` with `[{"time":0,"value":1,"ease":"linear"},{"time":D,"value":1.12}]`,
  `time` in frames from the clip's start. Start it on a cut.
- Text: add the `textTemplate` from `get_editing_guide` topic `text` at `/elements/-` on `track: 1`. The canvas is
  1920x1080, x and y from the centre, y up. Keep it off the face and the microphone.
- Motion graphics are code scenes (`get_editing_guide` topic `code-scenes`). Write one scene whose `parameters`
  choose what it shows, add it once, then `copy` it for each placement and change only `id`, `time`, `duration`
  and `parameters`. An image used inside a scene must first be added to the project with `add_to_edit`; set it as
  the scene's asset and remove the temporary clip in the same save.
- To remove a word that runs into the next with no pause, `trim_edit` refuses; split the clip at that point
  (`mode: split`) and remove the first piece instead. Tell the user to listen to that cut.
