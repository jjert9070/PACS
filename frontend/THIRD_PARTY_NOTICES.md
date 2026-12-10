# 프론트엔드 라이선스

이 앱은 교육용이며 의료기기 또는 임상 진단용으로 검증되지 않았습니다.

| 라이브러리                                      | 고정 버전                      | 라이선스     |
| ----------------------------------------------- | ------------------------------ | ------------ |
| Cornerstone3D core / tools / dicom-image-loader | 5.19.4                         | MIT          |
| VTK.js                                          | 36.4.1 (Cornerstone peer 버전) | BSD-3-Clause |
| React / React DOM                               | 19.3.1                         | MIT          |
| dicom-parser                                    | 1.8.21                         | MIT          |
| Lucide React                                    | 1.79.0                         | ISC          |

전체 런타임 의존성의 버전·출처·배포된 라이선스 본문은 `public/third-party-notices.txt`에 있습니다. `npm run build`가 lockfile과 설치된 패키지에서 다시 생성하고 배포 산출물에도 포함합니다. 상위 패키지에 본문이 없는 경우 해당 저장소의 라이선스 출처를 표시합니다. Cornerstone 공통 MIT 본문은 `public/cornerstone-license.txt`에도 포함합니다.

로그인 배경은 팀이 제공한 `docs/design/pacs_login_bg_mri_gantry.jpg`를 재사용했습니다. 시험 캡처의 영상·환자 정보는 저장소의 B 합성 시험 자료로 만들었습니다.

`overrides`는 알려진 하위 패키지 취약점 보완을 위해 adm-zip 0.6.1, fflate 0.7.5, DICOM loader의 uuid 11.1.1, CommonJS 개발 플러그인의 esbuild 0.28.2로 고정합니다. Cornerstone/VTK의 직접 peer 버전은 변경하지 않습니다. 변경 시 빌드·브라우저 디코딩과 `npm audit`를 다시 확인하세요.
