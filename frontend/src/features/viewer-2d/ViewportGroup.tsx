import { Viewport } from "./Viewport";

export function ViewportGroup(props: Parameters<typeof Viewport>[0]) {
  if (props.pane.displaymode !== "compare") return <Viewport {...props} />;
  return (
    <div className="source-result-grid">
      <Viewport
        {...props}
        pane={{
          ...props.pane,
          id: props.pane.id + "-original",
          displaymode: "original",
        }}
      />
      <Viewport
        {...props}
        centerReader={undefined}
        restoreCenter={undefined}
        pane={{
          ...props.pane,
          id: props.pane.id + "-processed",
          displaymode: "processed",
        }}
      />
    </div>
  );
}
