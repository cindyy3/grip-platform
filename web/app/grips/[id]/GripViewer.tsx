"use client";

// 3D view of a grip: the STL from the backend, a see-through pen through it,
// and a colored dot on each finger groove showing how that finger was measured.
//
// Units are mm. The STL has Z along the pen (Z=0 at the grip's bottom, the
// end nearest the writing tip). three.js uses Y as "up", so the whole scene is
// turned so the pen stands upright.

import { Canvas, useLoader } from "@react-three/fiber";
import { Bounds, OrbitControls } from "@react-three/drei";
import { Suspense, useMemo } from "react";
import { STLLoader } from "three/addons/loaders/STLLoader.js";
import type { FittedShape, Method } from "@/lib/api";
import { FINGERS } from "@/lib/api";

export const METHOD_COLOR: Record<Method, string> = {
  "3d": "#10b981",       // emerald
  "2d": "#0ea5e9",       // sky
  estimated: "#f59e0b",  // amber
};

function GripMesh({ url }: { url: string }) {
  const geometry = useLoader(STLLoader, url);
  useMemo(() => geometry.computeVertexNormals(), [geometry]);
  return (
    <mesh geometry={geometry} castShadow receiveShadow>
      <meshStandardMaterial color="#cbd5e1" roughness={0.6} metalness={0.05} />
    </mesh>
  );
}

function Pen({ shape }: { shape: FittedShape }) {
  const extra = 35;   // show some pen sticking out of each end
  const length = shape.lengthMM + 2 * extra;
  return (
    // cylinders are built along Y; turn it to lie along Z, centered on the grip
    <mesh position={[0, 0, shape.lengthMM / 2]} rotation={[Math.PI / 2, 0, 0]}>
      <cylinderGeometry args={[shape.penDiameter / 2, shape.penDiameter / 2, length, 32]} />
      <meshStandardMaterial color="#1e293b" transparent opacity={0.35} />
    </mesh>
  );
}

function GrooveMarkers({ shape, methods }: { shape: FittedShape; methods?: Record<string, Method> }) {
  const r0 = shape.outerDiameter / 2;
  const r1 = shape.topDiameter / 2;
  return (
    <>
      {shape.grooves.map((g, i) => {
        if (g.enabled === false) return null;   // no groove, no marker
        const a = (g.angle * Math.PI) / 180;
        // surface radius at this height (the grip may taper); sit the dot just
        // inside the surface, at the bottom of the groove
        const r = r0 + (r1 - r0) * (g.height / shape.lengthMM) - g.depth + 0.6;
        const method = methods?.[FINGERS[i]] ?? "estimated";
        return (
          <mesh key={i} position={[r * Math.cos(a), r * Math.sin(a), g.height]}>
            <sphereGeometry args={[1.6, 24, 24]} />
            <meshStandardMaterial color={METHOD_COLOR[method]} emissive={METHOD_COLOR[method]} emissiveIntensity={0.35} />
          </mesh>
        );
      })}
    </>
  );
}

export default function GripViewer({ stlURL, shape, methods }: {
  stlURL: string;
  shape: FittedShape;
  methods?: Record<string, Method>;
}) {
  return (
    <div className="h-[420px] w-full overflow-hidden rounded-xl border bg-gradient-to-b from-neutral-50 to-neutral-200 dark:from-neutral-900 dark:to-neutral-800">
      <Canvas camera={{ position: [90, 60, 90], fov: 35, near: 1, far: 2000 }} shadows>
        <ambientLight intensity={0.6} />
        <directionalLight position={[60, 120, 80]} intensity={1.2} castShadow />
        <directionalLight position={[-80, 40, -60]} intensity={0.4} />
        <Suspense fallback={null}>
          <Bounds fit clip observe margin={1.3}>
            {/* turn Z-up (grip) into three.js's Y-up */}
            <group rotation={[-Math.PI / 2, 0, 0]}>
              <GripMesh url={stlURL} />
              <Pen shape={shape} />
              <GrooveMarkers shape={shape} methods={methods} />
            </group>
          </Bounds>
        </Suspense>
        <OrbitControls makeDefault enableDamping />
      </Canvas>
    </div>
  );
}
