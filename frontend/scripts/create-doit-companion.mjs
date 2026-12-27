import { mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import * as THREE from "three";
import { GLTFExporter } from "three/addons/exporters/GLTFExporter.js";

// GLTFExporter uses FileReader in browsers. This small shim lets the same
// exporter produce a binary GLB from this offline asset-build script.
globalThis.FileReader = class {
  async readAsArrayBuffer(blob) {
    this.result = await blob.arrayBuffer();
    this.onloadend?.();
  }
};

const scene = new THREE.Scene();
const character = new THREE.Group();
character.name = "DoItCompanion";
scene.add(character);

const materials = {
  silver: new THREE.MeshPhysicalMaterial({ color: "#c8d0da", metalness: 0.72, roughness: 0.2, clearcoat: 1, clearcoatRoughness: 0.07 }),
  brightSilver: new THREE.MeshPhysicalMaterial({ color: "#e2e5eb", metalness: 0.56, roughness: 0.18, clearcoat: 1 }),
  graphite: new THREE.MeshPhysicalMaterial({ color: "#353944", metalness: 0.64, roughness: 0.24, clearcoat: 0.85 }),
  face: new THREE.MeshPhysicalMaterial({ color: "#20232d", metalness: 0.12, roughness: 0.26, clearcoat: 0.9, clearcoatRoughness: 0.1 }),
  purple: new THREE.MeshPhysicalMaterial({ color: "#8068db", metalness: 0.42, roughness: 0.22, clearcoat: 1, emissive: "#37236f", emissiveIntensity: 0.16 }),
  led: new THREE.MeshStandardMaterial({ color: "#9c85ff", emissive: "#6e56cf", emissiveIntensity: 2.1, metalness: 0.2, roughness: 0.2 }),
  iris: new THREE.MeshPhysicalMaterial({ color: "#9279f0", metalness: 0.32, roughness: 0.16, clearcoat: 1 }),
  pupil: new THREE.MeshPhysicalMaterial({ color: "#11131a", metalness: 0.12, roughness: 0.16, clearcoat: 1 }),
  white: new THREE.MeshPhysicalMaterial({ color: "#f3f2f0", roughness: 0.28, clearcoat: 0.7 }),
  rubber: new THREE.MeshStandardMaterial({ color: "#252833", roughness: 0.62 }),
};

function mesh(name, geometry, material, parent, position = [0, 0, 0]) {
  const object = new THREE.Mesh(geometry, material);
  object.name = name;
  object.position.set(...position);
  object.castShadow = true;
  object.receiveShadow = true;
  parent.add(object);
  return object;
}

function sphere(name, parent, position, scale, material, segments = 32) {
  const geometry = new THREE.SphereGeometry(1, segments, Math.max(16, Math.round(segments * 0.72)));
  geometry.scale(...scale);
  return mesh(name, geometry, material, parent, position);
}

function capsuleSegment(name, parent, from, to, startRadius, endRadius, material) {
  const a = new THREE.Vector3(...from);
  const b = new THREE.Vector3(...to);
  const direction = b.clone().sub(a);
  const geometry = new THREE.CylinderGeometry(endRadius, startRadius, direction.length(), 32, 1, false);
  geometry.translate(0, direction.length() / 2, 0);
  geometry.computeVertexNormals();
  const object = mesh(name, geometry, material, parent, from);
  object.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.normalize());
  sphere(`${name}.Joint`, parent, to, [endRadius, endRadius, endRadius], material);
  return object;
}

function latheGeometry(profile, segments = 48) {
  return new THREE.LatheGeometry(profile.map(([radius, y]) => new THREE.Vector2(radius, y)), segments);
}

function createHelmetShell() {
  const rows = 72;
  const columns = 112;
  const positions = [];
  const indices = [];
  for (let row = 0; row <= rows; row += 1) {
    const theta = row / rows * Math.PI;
    const y = Math.cos(theta);
    const jaw = y < -0.25 ? 1 - (-y - 0.25) * 0.1 : 1;
    for (let column = 0; column <= columns; column += 1) {
      const phi = column / columns * Math.PI * 2;
      positions.push(Math.sin(theta) * Math.cos(phi) * 0.96 * jaw, y * 1.02, Math.sin(theta) * Math.sin(phi) * 0.81);
      if (row < rows && column < columns) {
        const a = row * (columns + 1) + column;
        const b = a + columns + 1;
        indices.push(a, a + 1, b, a + 1, b + 1, b);
      }
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geometry.setIndex(indices);
  geometry.computeVertexNormals();
  return geometry;
}

function createVisorShape() {
  const shape = new THREE.Shape();
  shape.moveTo(-0.47, 0.5);
  shape.bezierCurveTo(-0.18, 0.64, 0.19, 0.64, 0.47, 0.5);
  shape.bezierCurveTo(0.65, 0.41, 0.7, 0.24, 0.68, 0.02);
  shape.bezierCurveTo(0.66, -0.29, 0.51, -0.51, 0.31, -0.61);
  shape.bezierCurveTo(0.12, -0.7, -0.12, -0.7, -0.31, -0.61);
  shape.bezierCurveTo(-0.51, -0.51, -0.66, -0.29, -0.68, 0.02);
  shape.bezierCurveTo(-0.7, 0.24, -0.65, 0.41, -0.47, 0.5);
  return shape;
}

function curvedPanel(shape, lift = 0.014) {
  const geometry = new THREE.ShapeGeometry(shape, 40);
  const positions = geometry.getAttribute("position");
  for (let i = 0; i < positions.count; i += 1) {
    const x = positions.getX(i);
    const y = positions.getY(i);
    const inside = Math.max(0.02, 1 - x * x / (0.96 * 0.96) - y * y / (1.02 * 1.02));
    positions.setZ(i, 0.81 * Math.sqrt(inside) + lift);
  }
  positions.needsUpdate = true;
  geometry.computeVertexNormals();
  return geometry;
}

function curvedTrim(shape) {
  const points = shape.getPoints(120).map((point) => {
    const inside = Math.max(0.02, 1 - point.x * point.x / (0.96 * 0.96) - point.y * point.y / (1.02 * 1.02));
    return new THREE.Vector3(point.x, point.y, 0.81 * Math.sqrt(inside) + 0.028);
  });
  return new THREE.TubeGeometry(new THREE.CatmullRomCurve3(points, true), 144, 0.023, 10, true);
}

function createHeadphoneCup(radius, depth) {
  const geometry = latheGeometry([
    [0, -depth / 2], [radius * 0.65, -depth / 2], [radius * 0.9, -depth * 0.39],
    [radius, -depth * 0.16], [radius, depth * 0.18], [radius * 0.88, depth * 0.43], [radius * 0.62, depth / 2], [0, depth / 2],
  ]);
  geometry.rotateX(Math.PI / 2);
  return geometry;
}

function createHeadBand() {
  const curve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.78, 0.28, -0.05), new THREE.Vector3(-0.72, 0.67, -0.08),
    new THREE.Vector3(-0.46, 0.98, -0.11), new THREE.Vector3(0, 1.08, -0.13),
    new THREE.Vector3(0.46, 0.98, -0.11), new THREE.Vector3(0.72, 0.67, -0.08),
    new THREE.Vector3(0.78, 0.28, -0.05),
  ]);
  return new THREE.TubeGeometry(curve, 72, 0.085, 16, false);
}

const head = new THREE.Group();
head.name = "Head";
head.position.y = 2.55;
character.add(head);
mesh("HelmetShell", createHelmetShell(), materials.silver, head);
const visorShape = createVisorShape();
mesh("FaceDisplay", curvedPanel(visorShape), materials.face, head);
mesh("VisorPurpleGasket", curvedTrim(visorShape), materials.purple, head);
mesh("HeadphoneBand", createHeadBand(), materials.graphite, head);

for (const side of [-1, 1]) {
  const suffix = side < 0 ? "L" : "R";
  const cup = new THREE.Group();
  cup.name = `Headphone.${suffix}`;
  cup.position.set(side * 0.84, 0.25, 0.22);
  cup.rotation.set(0, side * -0.09, side * -0.07);
  head.add(cup);
  mesh(`HeadphoneCup.${suffix}`, createHeadphoneCup(0.21, 0.3), materials.graphite, cup);
  mesh(`HeadphonePlate.${suffix}`, createHeadphoneCup(0.16, 0.1), materials.brightSilver, cup, [0, 0, 0.18]);
  const ring = new THREE.Mesh(new THREE.TorusGeometry(0.135, 0.022, 12, 48), materials.led);
  ring.name = `HeadphoneLED.${suffix}`;
  ring.position.z = 0.25;
  ring.scale.y = 1.7;
  cup.add(ring);
}

for (const side of [-1, 1]) {
  const suffix = side < 0 ? "L" : "R";
  const eye = new THREE.Group();
  eye.name = `Eye.${suffix}`;
  eye.position.set(side * 0.3, 0.08, 0.77);
  head.add(eye);
  const eyeShape = new THREE.Shape();
  eyeShape.moveTo(-0.225, 0);
  eyeShape.bezierCurveTo(-0.16, 0.13, 0.15, 0.13, 0.225, 0);
  eyeShape.bezierCurveTo(0.15, -0.1, -0.15, -0.1, -0.225, 0);
  mesh(`Sclera.${suffix}`, new THREE.ShapeGeometry(eyeShape, 28), materials.white, eye, [0, 0, 0.018]);
  sphere(`Iris.${suffix}`, eye, [0, -0.006, 0.055], [0.12, 0.105, 0.043], materials.iris, 40);
  sphere(`Pupil.${suffix}`, eye, [0, -0.01, 0.09], [0.061, 0.077, 0.026], materials.pupil, 32);
  sphere(`EyeGlint.${suffix}`, eye, [0.024, 0.027, 0.114], [0.018, 0.018, 0.01], materials.white, 20);
  const upper = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.21, 0.005, 0.04), new THREE.Vector3(-0.13, 0.07, 0.045),
    new THREE.Vector3(0, 0.085, 0.048), new THREE.Vector3(0.13, 0.07, 0.045), new THREE.Vector3(0.21, 0.005, 0.04),
  ]);
  mesh(`UpperEyelid.${suffix}`, new THREE.TubeGeometry(upper, 24, 0.016, 8), materials.face, eye);
  const lower = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.2, 0, 0.04), new THREE.Vector3(-0.12, -0.055, 0.045),
    new THREE.Vector3(0, -0.07, 0.048), new THREE.Vector3(0.12, -0.055, 0.045), new THREE.Vector3(0.2, 0, 0.04),
  ]);
  mesh(`LowerEyelid.${suffix}`, new THREE.TubeGeometry(lower, 24, 0.011, 8), materials.brightSilver, eye);

  const brow = new THREE.Group();
  brow.name = `Brow.${suffix}`;
  brow.position.set(side * 0.3, 0.29, 0.78);
  brow.rotation.z = side * -0.04;
  head.add(brow);
  const browCurve = new THREE.CatmullRomCurve3([
    new THREE.Vector3(-0.23, -0.01, 0), new THREE.Vector3(-0.11, 0.035, 0.015),
    new THREE.Vector3(0.07, 0.045, 0.02), new THREE.Vector3(0.24, -0.01, 0),
  ]);
  mesh(`BrowMesh.${suffix}`, new THREE.TubeGeometry(browCurve, 24, 0.025, 8), materials.rubber, brow);
}

const mouth = new THREE.Group();
mouth.name = "Mouth";
mouth.position.set(0, -0.38, 0.8);
head.add(mouth);
const mouthShape = new THREE.Shape();
mouthShape.moveTo(-0.09, 0);
mouthShape.bezierCurveTo(-0.055, 0.04, 0.055, 0.04, 0.09, 0);
mouthShape.bezierCurveTo(0.055, -0.04, -0.055, -0.04, -0.09, 0);
mesh("MouthMesh", new THREE.ExtrudeGeometry(mouthShape, { depth: 0.025, bevelEnabled: true, bevelSegments: 3, steps: 1, bevelSize: 0.008, bevelThickness: 0.01 }), materials.rubber, mouth);

const torso = new THREE.Group();
torso.name = "Torso";
torso.position.y = 1.25;
character.add(torso);
mesh("ChestArmor", latheGeometry([
  [0.22, -0.52], [0.36, -0.48], [0.48, -0.28], [0.51, -0.06], [0.44, 0.16], [0.31, 0.34], [0, 0.38],
]), materials.silver, torso);
mesh("CollarCore", new THREE.TorusGeometry(0.32, 0.075, 16, 64), materials.graphite, torso, [0, 0.34, 0]);
mesh("CollarAccent", new THREE.TorusGeometry(0.33, 0.022, 10, 64), materials.purple, torso, [0, 0.34, 0.02]);
const chestShape = new THREE.Shape();
chestShape.moveTo(-0.25, 0.18); chestShape.lineTo(0.25, 0.18); chestShape.lineTo(0.2, -0.2); chestShape.quadraticCurveTo(0, -0.3, -0.2, -0.2); chestShape.closePath();
mesh("ChestPlate", new THREE.ExtrudeGeometry(chestShape, { depth: 0.07, bevelEnabled: true, bevelSegments: 3, bevelSize: 0.035, bevelThickness: 0.03 }), materials.brightSilver, torso, [0, -0.1, 0.43]);
mesh("ChestCore", new THREE.SphereGeometry(0.07, 32, 24), materials.led, torso, [0, -0.1, 0.525]);

for (const side of [-1, 1]) {
  const suffix = side < 0 ? "L" : "R";
  const shoulder = [side * 0.48, 0.2, 0.01];
  const elbow = [side * 0.88, -0.05, 0.01];
  const wrist = [side * 1.18, -0.27, 0.045];
  sphere(`Shoulder.${suffix}`, torso, shoulder, [0.19, 0.2, 0.2], materials.graphite);
  sphere(`ShoulderCap.${suffix}`, torso, [side * 0.49, 0.21, 0.05], [0.16, 0.17, 0.19], materials.silver);
  capsuleSegment(`UpperArm.${suffix}`, torso, shoulder, elbow, 0.14, 0.115, materials.silver);
  sphere(`Elbow.${suffix}`, torso, elbow, [0.125, 0.125, 0.125], materials.purple);
  capsuleSegment(`Forearm.${suffix}`, torso, elbow, wrist, 0.12, 0.09, materials.silver);
  const cuff = mesh(`WristCuff.${suffix}`, new THREE.TorusGeometry(0.095, 0.025, 12, 32), materials.graphite, torso, wrist);
  cuff.rotation.x = Math.PI / 2;
  sphere(`Hand.${suffix}`, torso, [wrist[0] + side * 0.07, wrist[1] - 0.04, wrist[2]], [0.12, 0.1, 0.115], materials.brightSilver);
}

for (const side of [-1, 1]) {
  const suffix = side < 0 ? "L" : "R";
  const hip = [side * 0.22, -0.42, 0];
  const knee = [side * 0.25, -0.76, 0.015];
  const ankle = [side * 0.27, -1.03, 0.015];
  capsuleSegment(`Thigh.${suffix}`, torso, hip, knee, 0.155, 0.13, materials.silver);
  sphere(`Knee.${suffix}`, torso, knee, [0.135, 0.12, 0.135], materials.graphite);
  capsuleSegment(`Shin.${suffix}`, torso, knee, ankle, 0.12, 0.095, materials.brightSilver);
  sphere(`Boot.${suffix}`, torso, [side * 0.27, -1.12, 0.09], [0.17, 0.12, 0.24], materials.graphite);
  sphere(`BootAccent.${suffix}`, torso, [side * 0.27, -1.055, 0.23], [0.115, 0.035, 0.03], materials.purple);
}

character.traverse((object) => {
  if (object.isMesh) {
    object.castShadow = true;
    object.receiveShadow = true;
  }
});

const exporter = new GLTFExporter();
const output = await exporter.parseAsync(scene, { binary: true, onlyVisible: true, trs: false });
const target = resolve("public/models/doit-companion.glb");
mkdirSync(resolve("public/models"), { recursive: true });
writeFileSync(target, Buffer.from(output));
console.log(`Wrote ${target} (${Buffer.byteLength(output)} bytes)`);
