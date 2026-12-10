# BC → A VTK.js 3D 및 MPR 데이터 전달 규격 (`vtk_handoff.py`)

이 문서는 `intergrationBCv3`에서 B의 [mpr_volume.py](../../mpr_volume.py) 결과를 A 3차(`A-D09`, `mpr_3d_ui.py`)의 **VTK.js (BSD-3-Clause)** Streamlit 커스텀 컴포넌트로 넘기는 데이터 계약을 정의합니다.

## 1. 좌표계와 축 순서 (전치 없음, DICOM LPS mm)

`mpr_volume.Volume.voxels`는 NumPy C-order `(k, i, j) = (slices, rows, columns)`이며 `j`(열)가 메모리에서 가장 빠르게 증가합니다. `VTK.js`의 `vtkImageData` 스칼라 배열도 `i_vtk`가 가장 빠르게 증가하므로 `(i_vtk, j_vtk, k_vtk) = (j, i, k)`로 대응하면 메모리 전치 없이 `Volume.affine()`과 정확히 일치합니다.

| VTK.js 필드 | `mpr_volume.Volume` 대응 | 설명 |
| --- | --- | --- |
| `dimensions` | `[columns, rows, slices]` | VTK `(nx, ny, nz)` |
| `spacing` | `[spacing_mm[2], spacing_mm[1], spacing_mm[0]]` | `(열 간격, 행 간격, 슬라이스 간격)` mm |
| `origin` | `list(origin_mm)` | 첫 정렬 슬라이스의 `ImagePositionPatient` (LPS mm) |
| `direction` | `[*row_direction, *column_direction, *normal]` | 9원소 **column-major** 3×3 방향 행렬 (`vtkImageData.setDirection`) |
| `scalars_b64` | `voxels.astype("<f4")` (또는 `"<i2"`) base64 | 리틀엔디안 C-order 버퍼, `Float32Array` 또는 `Int16Array`로 바로 복원 |

검증 식:

```text
vtk_index_to_world(payload, j, i, k) == Volume.affine() @ [k, i, j, 1]
scalars[j + nx * (i + ny * k)]      == Volume.voxels[k, i, j]
```

## 2. Python 호출 방법

```python
from mpr_volume import build_volume, oblique_slice, surface_points
from vtk_handoff import (
    load_series_vtk_bundle,
    slice_to_2d_fallback,
    surface_points_to_vtk_polydata,
    volume_to_vtk_image_data,
)

# (권장) C 저장소에서 소유자 및 해시 검증을 거쳐 시리즈 전체를 VTK.js 번들로 한 번에 로드
bundle = load_series_vtk_bundle(
    project_id, session, root, selected_study, series_uid,
    threshold=300.0, dtype="float32",
)
vtk_volume_payload = bundle["vtk_image_data"]
vtk_surface_payload = bundle["vtk_surface_points"]

# (직접 변환) 이미 메모리에 있는 Volume에서 변환
volume = build_volume(slices)
vtk_volume_payload = volume_to_vtk_image_data(volume, dtype="float32")
vtk_surface_payload = surface_points_to_vtk_polydata(surface_points(volume, threshold=300.0))

# (WebGL 미지원 폴백) 2D MPR/사선/MIP 단면을 PNG base64로 변환
fallback_2d = slice_to_2d_fallback(oblique_slice(volume, center_mm, normal, up, (256, 256), 0.5))
```

## 3. VTK.js 컴포넌트 복원 예시 (`st.components.v1`)

```javascript
function decodeBase64Float32(b64) {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}

// 1) vtkImageData (3D 볼륨 렌더링 및 VTK.js MPR)
const imageData = vtkImageData.newInstance();
imageData.setDimensions(payload.dimensions);
imageData.setSpacing(payload.spacing);
imageData.setOrigin(payload.origin);
imageData.setDirection(payload.direction);
const scalars = vtkDataArray.newInstance({
  name: "ModalityValues",
  values: decodeBase64Float32(payload.scalars_b64),
  numberOfComponents: 1,
});
imageData.getPointData().setScalars(scalars);

// 2) vtkPolyData (surface_points 3D 경계 점군)
const polyData = vtkPolyData.newInstance();
polyData.getPoints().setData(decodeBase64Float32(surfacePayload.points_b64), 3);
```

## 4. 안전과 폴백 원칙

- 거리, 면적, HU, 3D 좌표 계산은 VTK.js 화면 픽셀이 아니라 서버의 `measurement_tools.py`와 `mpr_volume.py` 결과를 그대로 사용합니다.
- 모든 파생 3D 및 MPR 화면은 원본과 구분 표시하고 `payload["derivation"]` 정보를 함께 보여 줍니다.
- 접속 브라우저에서 WebGL 2 컨텍스트 생성에 실패하면 `mpr_volume.orthogonal_slice`, `oblique_slice`, `maximum_intensity_projection` 기반 2D 이미지 폴백으로 전환합니다.
- 실제 `VTK.js` 번들 또는 패키지를 추가할 때 `THIRD_PARTY_NOTICES.md`에 확정 버전과 BSD-3-Clause 원문 고지를 함께 반영합니다.
