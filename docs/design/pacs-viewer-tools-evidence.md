# PACS 뷰어 도구 구현 및 의학 소프트웨어 공식 문서 근거

이 문서는 우리 PACS 워크스테이션에 구현된 임상 뷰어 도구(필수 측정 도구 + 고급 2D 및 3D/MPR 도구 1~15번)가 어떤 실제 의학 영상 소프트웨어의 공식 문서와 사용자 매뉴얼에 근거해 설계되었는지 정리합니다.

## 1. 로컬 보관 공식 상용 PACS 매뉴얼 (`manuals_local/`)
- `manuals_local/INFINITT_PACS_User_Guide.pdf` (INFINITT PACS 공식 사용자 가이드)
- `manuals_local/Philips_Vue_PACS_IFU.pdf` (Philips Vue PACS Instructions for Use)
- `manuals_local/RadiAnt_DICOM_Viewer_Manual.pdf` (RadiAnt DICOM Viewer 공식 매뉴얼)
- `manuals_local/Sectra_PACS_Quick_Reference.pdf` (Sectra PACS IDS7 Quick Reference)

## 2. 온라인 공식 기술 문서 출처
- **OHIF Viewer / Cornerstone3D Tools**: https://www.cornerstonejs.org/ 및 https://github.com/OHIF/Viewers
- **RadiAnt DICOM Viewer 공식 매뉴얼**: https://www.radiantviewer.com/dicom-viewer-manual/
- **3D Slicer Segment Editor 공식 문서**: https://slicer.readthedocs.io/en/latest/user_guide/modules/segmenteditor.html
- **Horos / OsiriX ROI 및 Region Growing 문서**: https://horosproject.org/

## 3. 도구별 의학 소프트웨어 근거 매핑

| 번호 | 구현 도구 (코드 키) | 근거 의학 소프트웨어 | 공식 문서상 기능 정의 및 임상 목적 |
| :--- | :--- | :--- | :--- |
| 1 | 커서 기준 확대 및 1:1 실제 픽셀 (`onWheel`, `1:1`) | Sectra IDS7, INFINITT PACS, RadiAnt | 마우스 커서 위치를 고정점으로 확대해 병변 시선 이탈을 방지하고, True Size(1:1)로 원본 해상도를 확인 |
| 2 | 영역 확대 (`box_zoom`) | Sectra IDS7, INFINITT PACS, Philips Vue | 관심 영역을 사각형으로 드래그해 즉시 뷰포트에 꽉 차게 확대 |
| 3 | 영역 자동 W/L (`auto_wl`) | RadiAnt, Horos, Sectra IDS7 | 지정한 ROI 박스 내 픽셀 분포(2~98 퍼센타일)로 최적 Window Center 및 Window Width 자동 산출 |
| 4 | 컬러 LUT 의사색상 맵 (`view.lut`) | OHIF, RadiAnt, Horos, 3D Slicer | Grayscale 외 PET, Hot Iron, Rainbow, Bone, Viridis 컬러맵으로 미세 농도 차이와 핵의학/관류 영상 판독 지원 |
| 5 | 멀티페인 동기화 링크 (`paneSync`) | INFINITT PACS, Sectra IDS7, Philips Vue, OHIF | 1×2, 2×2 비교 화면에서 스크롤, 확대/이동, W/L, LUT를 여러 창에 동시 연동 |
| 6 | 척추 및 병변 순차 번호 스탬프 (`stamp`) | Sectra IDS7, INFINITT PACS 7.0+ | 클릭마다 `C1~S1` 척추 번호 또는 `#1~#N` 병변 번호를 자동 증가시켜 빠르게 라벨링 |
| 7 | 주석 일괄 숨김 및 잠금 (`Shift+H`, Lock) | INFINITT PACS, Sectra IDS7, OHIF | 단축키로 모든 오버레이를 즉시 숨겨 원본 영상만 확인하고, 잠금으로 실수 이동 및 삭제 방지 |
| 8 | 디지털 셔터 마스킹 (`shutter`) | Sectra IDS7, INFINITT PACS, Philips Vue | X-ray/CT 주변부 고휘도 배경과 눈부심을 어둡게 가려 판독 대비 향상 및 피로 감소 |
| 9 | 정형외과 수직/수평 기준선 및 3점 원 피팅 (`ref_line`, `circle3`) | Sectra Orthopaedics, INFINITT PACS, RadiAnt | 골반 기울기, 다리 길이 차이 비교용 직교 기준선 및 대퇴골두/관절 반지름 측정용 3점 외접원 피팅 |
| 10 | 수동 스케일 캘리브레이션 (`calibrate`) | RadiAnt, Horos, Sectra Orthopaedics | DICOM `PixelSpacing`이 없는 CR/DX 영상에서 기준 물체 길이(mm)로 임시 물리 스케일 보정 (B 서버 검증과 명확히 분리 표시) |
| 11 | 매직완드 HU 시드 자동 ROI (`magic_wand`) | Horos/OsiriX (Grow Region), 3D Slicer | 클릭한 시드 픽셀에서 HU 허용 오차 내 연결 영역을 4방향 탐색으로 자동 추출해 면적 및 HU 통계 산출 |
| 12 | Thick-Slab MPR (`MIP`, `MinIP`, `AIP`) | RadiAnt, Horos, Philips Vue, OHIF | MPR 단면 두께를 조절해 혈관(MIP), 기도 및 폐기종(MinIP), 노이즈 저감(AIP) 투영 영상 생성 |
| 13 | Oblique 회전 교차선 (`crosshairAngle`) | OHIF `CrosshairsTool`, RadiAnt Oblique MPR | 3면 MPR 교차선을 회전시켜 해부학 축에 맞춘 비스듬한 단면(Oblique) 관찰 |
| 14 | 세그멘테이션/임계값 브러시 및 3D 부피 (`seg_brush`) | 3D Slicer Segment Editor (`Paint`, `Threshold`), Cornerstone3D `BrushTool` | 원형 브러시 칠하기/지우기와 HU 임계값 제한(뼈, 연부조직 등) 및 다중 슬라이스 누적 3D 부피(`mL / cm³`) 계산 |
| 15 | 3D 볼륨 가위 (`3D Scissors`) | 3D Slicer Segment Editor (`Scissors`), RadiAnt 3D Scalpel | 3D 볼륨 위 자유곡선 올가미 영역의 복셀을 잘라내 갈비뼈나 검사대 등 방해 구조 제거 및 원클릭 복원 |
| 필수 | 양방향 RECIST (`bidirectional`), HU 프로브 (`probe`), 다각형/자유곡선/타원 ROI, 꺾은선 (`polyline`), 인라인 화살표/메모 편집 | OHIF Cornerstone3D (`BidirectionalTool`, `ProbeTool`, `PlanarFreehandROITool`), RadiAnt, Sectra | 종양 장경×단경(RECIST 1.1), 스팟 HU 측정, 비정형 병변 면적과 Mean/SD/Min/Max HU 통계, 시선 이동 없는 영상 위 인라인 색상 및 의미 편집 |
