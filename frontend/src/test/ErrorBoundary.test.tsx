import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { ErrorBoundary } from "../ErrorBoundary";

function Boom({ shouldThrow }: { shouldThrow: boolean }) {
  if (shouldThrow) throw new Error("Simulated memory corruption");
  return <div>정상 화면 복구됨</div>;
}

it("catches render crashes and allows safe recovery without losing controls", async () => {
  const spy = vi.spyOn(console, "error").mockImplementation(() => {});
  const onBack = vi.fn();
  const user = userEvent.setup();

  render(
    <ErrorBoundary
      title="3D / MPR 렌더링 안전 복구"
      fallbackActionLabel="2D 뷰어로 복귀"
      onFallbackAction={onBack}
    >
      <Boom shouldThrow={true} />
    </ErrorBoundary>,
  );

  expect(screen.getByRole("alert")).toBeVisible();
  expect(screen.getByText("3D / MPR 렌더링 안전 복구")).toBeVisible();
  expect(screen.getByText("Simulated memory corruption")).toBeVisible();

  await user.click(screen.getByRole("button", { name: "2D 뷰어로 복귀" }));
  expect(onBack).toHaveBeenCalledTimes(1);
  spy.mockRestore();
});
