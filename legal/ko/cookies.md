# Last-Mile 쿠키 및 로컬 저장소 정책

버전 3.0 · 최종 수정일: 2026년 12월 25일 · 게시 시점부터 시행

관련 문서: [개인정보 처리방침](privacidad.md) · [지역별 부속서](anexo-regional.md)

---

## 1. 사용하는 항목

현재 Last-Mile은 사이트와 세션이 작동하는 데 **필요한 저장소만 사용합니다**. 분석, 광고 또는 제3자 추적용 쿠키는 사용하지 않습니다.

| 이름 | 유형 | 목적 | 보존 기간 |
|---|---|---|---|
| 세션 토큰 | 브라우저 로컬 저장소 | 관리 화면의 로그인 상태 유지 | 로그아웃하거나 만료될 때까지 |
| `lastmile_lang` | 로컬 저장소 | 선택한 언어 기억 | 삭제할 때까지 |
| `cookie_consent` | 로컬 저장소 | 이 고지에 대한 귀하의 선택 기억 | 90일 |
| `lastmile_install_dismissed` | 로컬 저장소 | 웹 앱 설치를 다시 안내하지 않음 | 삭제할 때까지 |

이 저장소는 필수적인 것이므로 동의가 필요하지 않습니다(ePrivacy 지침 제5조 제3항 및 이에 상응하는 규정, 예컨대 독일의 TDDDG 제25조, CNIL 또는 AEPD의 가이드라인, 영국의 PECR).

## 2. 제3자 콘텐츠

글꼴과 일부 라이브러리를 표시하기 위해 이 사이트는 **Google Fonts** 및 콘텐츠 전송 네트워크(jsDelivr, Socket.IO)에서 리소스를 불러옵니다. 이를 불러올 때 귀하의 브라우저는 귀하의 IP 주소를 해당 제공자에게 전송합니다. [[CONFIRMAR: alojar las tipografías y librerías en el propio servidor para evitar esta transferencia; ver arreglos-de-codigo.md]]

## 3. 분석 또는 마케팅을 추가하는 경우

향후 분석 또는 마케팅 쿠키를 사용하게 되면, 이는 **귀하가 동의한 후에만** 활성화되며, 고지의 첫 화면에 "동의"와 "거부" 버튼을 동일하게 눈에 띄도록 표시하고, 사전에 이 정책을 업데이트합니다. 현재 사이트의 고지는 지금은 사용하지 않는 분석 및 마케팅 범주를 언급하고 있습니다. [[CONFIRMAR: ajustar el texto del banner a lo que realmente se usa; ver arreglos-de-codigo.md]]

## 4. 삭제 방법

브라우저 설정에서 로컬 저장소를 삭제할 수 있습니다. 세션 토큰을 삭제하면 다시 로그인하여야 합니다.
