import type { FrameDraft, Pane } from "../../entities";

/** Navigate a stack without treating unrelated source indexes as registered positions. */
export function navigateFrames(
  panes: (Pane | null)[],
  index: number,
  target: number,
  linked: boolean,
  restore: (pane: Pane, frame: number) => FrameDraft,
): (Pane | null)[] {
  const current = panes[index];
  if (
    !current ||
    !Number.isInteger(target) ||
    target < 0 ||
    target >= current.source.frameCount
  )
    return panes;
  const delta = target - current.frame;
  return panes.map((pane, i) => {
    if (
      !pane ||
      (i !== index && (!linked || pane.source.hash !== current.source.hash))
    )
      return pane;
    const next =
      i === index
        ? target
        : Math.max(0, Math.min(pane.source.frameCount - 1, pane.frame + delta));
    if (next === pane.frame) return pane;
    const draft = pane.frames[next] ?? restore(pane, next);
    return {
      ...pane,
      frame: next,
      viewRevision: pane.viewRevision + 1,
      selected: null,
      frames: {
        ...pane.frames,
        [next]: {
          ...draft,
          // View navigation belongs to the stack; annotations and results stay frame-scoped.
          view: structuredClone(pane.frames[pane.frame].view),
        },
      },
    };
  });
}
