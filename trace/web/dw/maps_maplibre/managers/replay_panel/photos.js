/* TRACE CHANGE (see ../../../NOTICE): the upstream module reveals photos along the replay and imports
   replay_photo_layer / replay_photo_stack / replay_photo_index. Trace has no photo source yet,
   so those three modules are not vendored and this keeps the same mixin methods as no-ops. */

/**
 * Photos revealed along the replay as the marker passes them.
 * Mixed into ReplayPanel; `this` is the ReplayPanel.
 */
export const photos = {
  setupReplayPhotos() {},
  updateRevealedPhotos(playheadMs) {
    if (playheadMs !== null && playheadMs !== undefined) this._lastPlayheadMs = playheadMs
  },
  resetReplayPhotos() {},
  refreshReplayPhotos() {},
  teardownReplayPhotos() {},
}
