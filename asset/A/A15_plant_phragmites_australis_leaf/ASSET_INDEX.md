# A15 갈대 잎 절편

2026-11-29 · leaf-r01 · 원본 B `B07_plant_phragmites_australis`의 별도 A 변형.

살아 있는 갈대 잎 한 장, 평행맥, 잎집과 고정된 짧은 줄기 절편. 꽃차례·고사 잎은 포함하지 않는다.

- [GPT Image 6면](sheet/gpt_image_r01/six_view.png) · [프롬프트·패널 해시·검수](sheet/gpt_image_r01/generation.json)
- [Blender 원본](3D/plant_phragmites_australis_leaf_r01.blend) · [모델 검증](3D/model_manifest_r01.json) · [출력 manifest](2D/leaf-r01/manifest.json)
- [모델 계약](document/plant_phragmites_australis_leaf_model.md) · [동작 계약](document/plant_phragmites_australis_leaf_movement.md) · [게임 배치·검증](../_pipeline_leaf_r01/README.md)

1,712삼각형, 512² 바탕색·Normal RGB/Roughness A 텍스처. 0°–330° 12방향, 360°는 0° 참조. 정지 정투영 6면과 좌우 접촉 3표본씩을 합쳐 90셀·450패스다. Blender 저장본 재개방·임의 seek·복귀를 검사했다.

게임의 고정 보행 지지선은 물리가 소유하고 잎 가장자리와 수중 부위만 시각 변형한다. 접촉은 하중·부력 실측이 아닌 게임 각색이다. 음식·피해·산란 권한은 없다.
