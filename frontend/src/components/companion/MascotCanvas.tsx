"use client";

import { Canvas } from "@react-three/fiber";
import { Environment, Lightformer } from "@react-three/drei";
import type { AvatarState } from "./DoItMascot";
import DoItMascot from "./DoItMascot";

function SpatialArchitecture() {
  return (
    <group>
      <mesh position={[-2.1, 0.15, -1.65]} rotation={[0.1, 0.18, -0.12]}>
        <torusGeometry args={[2.35, 0.012, 8, 160, Math.PI * 0.83]} />
        <meshBasicMaterial color="#d49a72" transparent opacity={0.16} depthWrite={false} />
      </mesh>
      <mesh position={[2.25, 0.08, -2]} rotation={[0.02, Math.PI, 0.1]}>
        <torusGeometry args={[2.65, 0.01, 8, 160, Math.PI * 0.72]} />
        <meshBasicMaterial color="#e5c6a0" transparent opacity={0.12} depthWrite={false} />
      </mesh>
      <mesh position={[0, -1.78, -0.8]} rotation={[Math.PI / 2, 0, 0]}>
        <torusGeometry args={[1.9, 0.009, 8, 120]} />
        <meshBasicMaterial color="#6e9ca8" transparent opacity={0.16} depthWrite={false} />
      </mesh>
    </group>
  );
}

interface Props {
  avatarState: AvatarState;
  audioLevel: number;
  reducedMotion: boolean;
}

export default function MascotCanvas({
  avatarState,
  audioLevel,
  reducedMotion,
}: Props) {
  return (
    <Canvas
      camera={{ position: [0, 1.85, 7], fov: 31 }}
      dpr={reducedMotion ? 1 : [1, 1.5]}
      frameloop="always"
      fallback={<div className="companion-canvas-fallback" role="img" aria-label="DoIt Buddy companion visual is unavailable">DoIt Buddy is here with you.</div>}
    >
      <ambientLight intensity={0.72} />
      <directionalLight
        position={[3, 3, 5]}
        intensity={1.55}
        color="#ffe1c4"
      />
      <pointLight
        position={[-2, 1.4, 2]}
        intensity={0.95}
        color="#d98769"
      />
      <pointLight
        position={[1.5, -1.1, -1]}
        intensity={0.52}
        color="#f0bd82"
      />

      <Environment resolution={128}>
        <Lightformer
          form="rect"
          intensity={2.8}
          position={[0, 4, -4]}
          scale={[6, 3, 1]}
          color="#ffdfbd"
        />
        <Lightformer
          form="rect"
          intensity={2.1}
          position={[-4, 0, 1]}
          scale={[2, 6, 1]}
          color="#a95f55"
        />
        <Lightformer
          form="rect"
          intensity={1.5}
          position={[4, 1, 2]}
          scale={[2, 5, 1]}
          color="#e6b47f"
        />
      </Environment>

      <SpatialArchitecture />
      <DoItMascot
        avatarState={avatarState}
        audioLevel={audioLevel}
        reducedMotion={reducedMotion}
      />
    </Canvas>
  );
}
