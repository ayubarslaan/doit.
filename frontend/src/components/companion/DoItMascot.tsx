"use client";

import { useRef } from "react";
import { useFrame } from "@react-three/fiber";
import * as THREE from "three";
import { clampOrbAudioLevel } from "@/lib/companion/orb-animation";

export type AvatarState =
  | "idle"
  | "listening"
  | "thinking"
  | "executing"
  | "speaking"
  | "confirming"
  | "celebrating"
  | "empathetic"
  | "error";

interface Props {
  avatarState: AvatarState;
  audioLevel: number;
  reducedMotion: boolean;
}

const randomBetween = (min: number, max: number) =>
  min + Math.random() * (max - min);

export default function DoItMascot({
  avatarState,
  audioLevel,
  reducedMotion,
}: Props) {
  const orb = useRef<THREE.Group>(null);
  const orbMaterial = useRef<THREE.MeshPhysicalMaterial>(null);

  const leftEye = useRef<THREE.Group>(null);
  const rightEye = useRef<THREE.Group>(null);

  const leftPupil = useRef<THREE.Mesh>(null);
  const rightPupil = useRef<THREE.Mesh>(null);

  const mouth = useRef<THREE.Mesh>(null);

  const voice = useRef(0);

  const blink = useRef({
    next: randomBetween(2.5, 6),
    start: -1,
    double: false,
  });

  useFrame(({ clock, pointer }, rawDelta) => {
    const delta = Math.min(rawDelta, 0.1);
    const t = clock.getElapsedTime();
    const motion = reducedMotion ? 0.12 : 1;

    const level =
      avatarState === "speaking"
        ? clampOrbAudioLevel(audioLevel)
        : 0;

    voice.current = THREE.MathUtils.damp(
      voice.current,
      level,
      level > voice.current ? 15 : 7,
      delta,
    );

    // Natural blinking
    const blinkState = blink.current;

    if (t >= blinkState.next) {
      blinkState.start = t;
      blinkState.double = Math.random() < 0.16;
      blinkState.next =
        t + randomBetween(2.5, 6) +
        (blinkState.double ? 0.33 : 0);
    }

    const pulse = (age: number) =>
      age < 0 || age > 0.14
        ? 0
        : Math.sin((age / 0.14) * Math.PI);

    const blinkAmount = Math.max(
      pulse(t - blinkState.start),
      blinkState.double
        ? pulse(t - blinkState.start - 0.18)
        : 0,
    );

    const eyeScale = Math.max(
      0.08,
      1 -
        blinkAmount * 0.94 +
        (avatarState === "listening" ? 0.05 : 0) -
        (avatarState === "celebrating" ? 0.15 : 0),
    );

    for (const eye of [leftEye.current, rightEye.current]) {
      if (eye) {
        eye.scale.y = THREE.MathUtils.damp(
          eye.scale.y,
          eyeScale,
          24,
          delta,
        );
      }
    }

    // Gentle orb breathing and floating
    if (orb.current) {
      const celebrating = avatarState === "celebrating";

      const bounce = celebrating
        ? Math.abs(Math.sin(t * 1.8)) * 0.025
        : 0;

      const breathing =
        1 + Math.sin(t * 0.8) * 0.012 * motion;

      const speakingPulse = voice.current * 0.035;

      orb.current.position.y = THREE.MathUtils.damp(
        orb.current.position.y,
        Math.sin(t * 0.8) * 0.035 * motion + bounce,
        3,
        delta,
      );

      orb.current.scale.set(
        breathing + speakingPulse,
        breathing + speakingPulse * 0.65,
        breathing + speakingPulse,
      );
    }

    // Expressive eye movement
    const pupilX =
        avatarState === "thinking" || avatarState === "executing"
        ? -0.045
        : avatarState === "listening" ||
            avatarState === "speaking"
          ? 0
          : pointer.x * 0.055;

    const pupilY =
        avatarState === "thinking" || avatarState === "executing"
        ? 0.045
        : avatarState === "listening" ||
            avatarState === "speaking"
          ? 0
          : pointer.y * 0.035;

    for (const pupil of [
      leftPupil.current,
      rightPupil.current,
    ]) {
      if (!pupil) continue;

      pupil.position.x = THREE.MathUtils.damp(
        pupil.position.x,
        pupilX,
        8,
        delta,
      );

      pupil.position.y = THREE.MathUtils.damp(
        pupil.position.y,
        pupilY,
        8,
        delta,
      );
    }

    // Minimal mouth movement
    if (mouth.current) {
      const target =
        avatarState === "celebrating"
          ? 0.96
          : avatarState === "empathetic"
            ? 0.8
            : avatarState === "error"
              ? 0.55
              : 0.7;

      mouth.current.scale.y = THREE.MathUtils.damp(
        mouth.current.scale.y,
        target + voice.current * 1.4,
        12,
        delta,
      );

      mouth.current.scale.x = THREE.MathUtils.damp(
        mouth.current.scale.x,
        1 + voice.current * 0.25,
        12,
        delta,
      );
    }

    // State-responsive orb glow
    if (orbMaterial.current) {
      const glow =
        avatarState === "listening"
          ? 0.32 + Math.abs(Math.sin(t * 3)) * 0.16
          : avatarState === "thinking" || avatarState === "executing"
            ? 0.3 + Math.sin(t * 2) * 0.06
            : avatarState === "speaking"
              ? 0.3 + voice.current * 0.5
              : avatarState === "celebrating"
                ? 0.48
                : 0.22;

      orbMaterial.current.emissiveIntensity =
        THREE.MathUtils.damp(
          orbMaterial.current.emissiveIntensity,
          glow,
          4,
          delta,
        );
    }
  });

  return (
    <group ref={orb}>
      {/* Hearthkeeper silhouette: soft mantle, gentle ears, cheeks and warm face. */}
      <mesh position={[0, -0.05, -0.18]} rotation={[0.18, -0.32, -0.12]} scale={[1.12, 0.84, 0.7]}>
        <torusGeometry args={[1.28, 0.045, 16, 112]} />
        <meshPhysicalMaterial color="#c88768" metalness={0.12} roughness={0.48} transparent opacity={0.62} clearcoat={0.35} />
      </mesh>
      <mesh position={[-0.83, 0.84, 0.22]} rotation={[0, 0, -0.48]} scale={[0.35, 0.58, 0.25]}>
        <sphereGeometry args={[1, 40, 40]} />
        <meshPhysicalMaterial color="#c98568" roughness={0.52} clearcoat={0.3} />
      </mesh>
      <mesh position={[0.83, 0.84, 0.22]} rotation={[0, 0, 0.48]} scale={[0.35, 0.58, 0.25]}>
        <sphereGeometry args={[1, 40, 40]} />
        <meshPhysicalMaterial color="#c98568" roughness={0.52} clearcoat={0.3} />
      </mesh>
      <mesh castShadow receiveShadow>
        <sphereGeometry args={[1.25, 96, 96]} />
        <meshPhysicalMaterial
          ref={orbMaterial}
          color="#d19472"
          emissive="#713f32"
          emissiveIntensity={0.2}
          roughness={0.32}
          metalness={0.02}
          clearcoat={1}
          clearcoatRoughness={0.12}
        />
      </mesh>

      {/* Subtle inner highlight */}
      <mesh scale={0.985}>
        <sphereGeometry args={[1.25, 64, 64]} />
        <meshBasicMaterial
          color="#b6d1d8"
          transparent
          opacity={0.035}
          side={THREE.BackSide}
        />
      </mesh>

      {/* Left eye */}
      <group ref={leftEye} position={[-0.39, 0.17, 1.22]}>
        <mesh scale={[0.235, 0.30, 0.09]}>
          <sphereGeometry args={[1, 48, 48]} />
          <meshPhysicalMaterial
            color="#FFFFFF"
            roughness={0.2}
          />
        </mesh>

        <mesh
          ref={leftPupil}
          position={[0, 0, 0.085]}
          scale={[0.11, 0.145, 0.065]}
        >
          <sphereGeometry args={[1, 40, 40]} />
          <meshPhysicalMaterial
            color="#438aa0"
            roughness={0.16}
            clearcoat={1}
          />
        </mesh>

        <mesh position={[0, 0, 0.137]} scale={[0.052, 0.078, 0.035]}>
          <sphereGeometry args={[1, 32, 32]} />
          <meshBasicMaterial color="#171326" />
        </mesh>

        <mesh position={[0.025, 0.055, 0.17]}>
          <sphereGeometry args={[0.022, 20, 20]} />
          <meshBasicMaterial color="white" />
        </mesh>
      </group>

      {/* Right eye */}
      <group ref={rightEye} position={[0.39, 0.17, 1.22]}>
        <mesh scale={[0.235, 0.30, 0.09]}>
          <sphereGeometry args={[1, 48, 48]} />
          <meshPhysicalMaterial
            color="#FFFFFF"
            roughness={0.2}
          />
        </mesh>

        <mesh
          ref={rightPupil}
          position={[0, 0, 0.085]}
          scale={[0.11, 0.145, 0.065]}
        >
          <sphereGeometry args={[1, 40, 40]} />
          <meshPhysicalMaterial
            color="#438aa0"
            roughness={0.16}
            clearcoat={1}
          />
        </mesh>

        <mesh position={[0, 0, 0.137]} scale={[0.052, 0.078, 0.035]}>
          <sphereGeometry args={[1, 32, 32]} />
          <meshBasicMaterial color="#171326" />
        </mesh>

        <mesh position={[0.025, 0.055, 0.17]}>
          <sphereGeometry args={[0.022, 20, 20]} />
          <meshBasicMaterial color="white" />
        </mesh>
      </group>

      {/* Small expressive mouth */}
      <mesh
        ref={mouth}
        position={[0, -0.34, 1.19]}
        scale={[1, 0.7, 0.5]}
      >
        <sphereGeometry args={[0.075, 32, 24]} />
        <meshBasicMaterial color="#273e4b" />
      </mesh>
    </group>
  );
}
