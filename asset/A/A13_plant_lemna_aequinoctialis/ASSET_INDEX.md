# A13 좀개구리밥

2026-11-29 · leaf-r01 · 원본 B `B12_plant_lemna_aequinoctialis`의 별도 A 변형.

비대칭 난형 엽상체, 세 잎맥·상면 돌기, 단일 뿌리와 날개 근초. B12 형상·UV를 독립 복제해 표시 길이를 조정했다.

- [GPT Image 6면](sheet/gpt_image_r01/six_view.png) · [프롬프트·패널 해시·검수](sheet/gpt_image_r01/generation.json)
- [Blender 원본](3D/plant_lemna_aequinoctialis_r01.blend) · [모델 검증](3D/model_manifest_r01.json) · [출력 manifest](2D/leaf-r01/manifest.json)
- [모델 계약](document/plant_lemna_aequinoctialis_model.md) · [동작 계약](document/plant_lemna_aequinoctialis_movement.md) · [게임 배치·검증](../_pipeline_leaf_r01/README.md)

2,802삼각형, 512² 바탕색·Normal RGB/Roughness A 텍스처. 0°–330° 12방향, 360°는 0° 참조. 정지 정투영 6면과 좌우 접촉 3표본씩을 합쳐 90셀·450패스다. Blender 저장본 재개방·임의 seek·복귀를 검사했다.

게임의 고정 보행 지지선은 물리가 소유하고 잎 가장자리와 수중 부위만 시각 변형한다. 접촉은 하중·부력 실측이 아닌 게임 각색이다. 음식·피해·산란 권한은 없다.
