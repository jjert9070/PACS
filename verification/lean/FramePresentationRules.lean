import Std

namespace PacsRules.FramePresentation

inductive FramePixels where
  | pending
  | gpu (renderedFrame : Nat)
  | png (requestedUrl decodedUrl : String)
  deriving Repr

def frameReady (frame : Nat) : FramePixels → Bool
  | .pending => false
  | .gpu renderedFrame => renderedFrame == frame
  | .png requestedUrl decodedUrl => requestedUrl != "" && decodedUrl == requestedUrl

theorem pending_hides_geometry (frame : Nat) :
    frameReady frame .pending = false := rfl

theorem other_gpu_frame_hides_geometry (frame renderedFrame : Nat)
    (different : renderedFrame ≠ frame) :
    frameReady frame (.gpu renderedFrame) = false := by
  simp [frameReady, different]

theorem missing_png_hides_geometry (frame : Nat) (decoded : String) :
    frameReady frame (.png "" decoded) = false := by
  simp [frameReady]

theorem other_png_hides_geometry (frame : Nat) (requested decoded : String)
    (different : decoded ≠ requested) :
    frameReady frame (.png requested decoded) = false := by
  simp [frameReady, different]

theorem confirmed_png_shows_geometry (frame : Nat) (url : String) (present : url ≠ "") :
    frameReady frame (.png url url) = true := by
  simp [frameReady, present]

end PacsRules.FramePresentation
