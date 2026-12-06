# GTA 7 Fan Edition (C++ & OpenGL)

**Disclaimer:** This game runs on top of the open-source Small Theft Auto (sTA) game. It is an unofficial fan-made project and is not affiliated with Rockstar Games or Take-Two Interactive.

A 3D open-world action sandbox built in **C++** and **OpenGL**, featuring rigged skeletal-animated characters, drivable vehicles, island districts connected by bridges and ramps, AI traffic, and missions.

## Features
- **Open-World 3D Island:** Multi-district city map with bridges, ramps, water, and street props.
- **Vehicles & Driving Physics:** Steal and drive multiple 3D cars around active city traffic.
- **Rigged 3D Characters:** Skeletal animation blending for walking, running, and entering vehicles.
- **Missions & HUD:** Built-in Dear ImGui interface, waypoints, and sandbox gameplay.

## Quick Start (Linux / ChromeOS)
```bash
git clone https://github.com
cd GTA-7
python3 tools/build_island.py
cmake -S . -B out/build/linux-debug -G Ninja -DCMAKE_BUILD_TYPE=Debug
cmake --build out/build/linux-debug
cd out/build/linux-debug
./sTA
```
**DISCLAIMER:** This game is ran on top of the open-source Small Theft Auto (sTA) game. It is an unofficial fan-made project and is not affiliated with Rockstar Games or Take-Two Interactive.
