// dev102: VOD full screen owner (VodPlayer.svelte, web). Zapp's controls live in the stage (video's parent), so
// only a full-screen stage can show them. The browser's own Full Screen (Firefox right-click > Full Screen, the
// native controls' button) takes the bare <video>: nothing of Zapp shows there and a mouse move woke nothing
// visible. Pure (vodfs102.test.js).
//   f: document.fullscreenElement; leaving: Zapp's own exit is on its way (exitFullscreen pops one level only).
//   'reset': out of full screen or on the stage (clear leaving, drop stand-in native controls)
//   'exit': our exit popped back onto the bare video: leave that too
//   'stage': the browser took the bare video: move full screen to the stage
//   'none': anything else (another element: not ours)
export function fsAct(f, stage, video, leaving) {
  if (!f || f === stage) return 'reset';
  if (f !== video) return 'none';
  return leaving ? 'exit' : 'stage';
}
