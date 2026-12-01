import { ApiError } from "../../shared/api";

export async function loadVtk() {
  await Promise.all([
    import("@kitware/vtk.js/Rendering/Profiles/Geometry"),
    import("@kitware/vtk.js/Rendering/Profiles/Volume"),
  ]);
  const modules = await Promise.all([
    import("@kitware/vtk.js/Rendering/Misc/GenericRenderWindow"),
    import("@kitware/vtk.js/Common/DataModel/ImageData"),
    import("@kitware/vtk.js/Common/Core/DataArray"),
    import("@kitware/vtk.js/Rendering/Core/ImageMapper"),
    import("@kitware/vtk.js/Rendering/Core/ImageSlice"),
    import("@kitware/vtk.js/Rendering/Core/VolumeMapper"),
    import("@kitware/vtk.js/Rendering/Core/Volume"),
    import("@kitware/vtk.js/Rendering/Core/ColorTransferFunction"),
    import("@kitware/vtk.js/Common/DataModel/PiecewiseFunction"),
    import("@kitware/vtk.js/Common/DataModel/PolyData"),
    import("@kitware/vtk.js/Common/DataModel/Plane"),
    import("@kitware/vtk.js/Rendering/Core/Mapper"),
    import("@kitware/vtk.js/Rendering/Core/Actor"),
    import("@kitware/vtk.js/Rendering/Core/Renderer"),
  ]);
  return modules.map((m) => m.default) as any[];
}

/** Lines run this far past the pane (see .mpr-crosshair-v/h) so a turned line still crosses all of it. */
export const CROSS_REACH = 2000;
export const planeNames = ["Sagittal · LPS X", "Coronal · LPS Y", "Axial · LPS Z"];

export function volumeErrorMessage(error: Error) {
  if (error instanceof ApiError && error.status === 422 && typeof error.payload === "string")
    return error.payload;
  return error.message;
}
