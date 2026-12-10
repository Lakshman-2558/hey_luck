import React, { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import type { OrbVisualState } from "@/types/assistant";

interface AIOrbCanvasProps {
  state: OrbVisualState;
  audioLevel: number;
  paused?: boolean;
  className?: string;
}

const CORE_VERTEX_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uPulse;
  varying vec3 vNormal;
  varying vec3 vPos;

  void main() {
    float wobble = sin(position.x * 4.5 + uTime * 2.2) * cos(position.y * 4.5 - uTime * 1.8) * uPulse;
    vec3 displaced = position + normal * wobble;
    vNormal = normalize(normalMatrix * normal);
    vPos = displaced;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(displaced, 1.0);
  }
`;

const CORE_FRAGMENT_SHADER = /* glsl */ `
  uniform float uTime;
  uniform vec3 uCoreColor;
  uniform vec3 uAccentColor;
  uniform float uIntensity;
  varying vec3 vNormal;
  varying vec3 vPos;

  void main() {
    float wave = 0.5 + 0.5 * sin(vPos.y * 6.0 + uTime * 2.4 + vPos.x * 4.0);
    float centerGlow = pow(max(0.0, vNormal.z), 1.35);
    vec3 col = mix(uAccentColor, uCoreColor, 0.45 + 0.55 * wave);
    col += vec3(0.45, 0.78, 1.0) * centerGlow * (0.55 + uIntensity * 0.55);
    float alpha = clamp(0.72 + centerGlow * 0.28, 0.0, 1.0);
    gl_FragColor = vec4(col, alpha);
  }
`;

const SHELL_VERTEX_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uEnergy;
  uniform float uWaveFreq;
  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vDisplacement;

  float gyroid(vec3 p) {
    return dot(sin(p), cos(p.yzx));
  }

  void main() {
    vec3 pos = position;
    float n1 = gyroid(pos * uWaveFreq + vec3(uTime * 0.65, uTime * 0.48, -uTime * 0.55));
    float n2 = gyroid(pos * (uWaveFreq * 1.85) - vec3(uTime * 1.05, -uTime * 0.75, uTime * 0.42));
    float disp = (n1 * 0.62 + n2 * 0.38) * uEnergy;
    float breath = sin(uTime * 1.35) * 0.014;
    vec3 displaced = pos + normal * (disp + breath);

    vDisplacement = disp;
    vec4 mvPosition = modelViewMatrix * vec4(displaced, 1.0);
    vViewPos = -mvPosition.xyz;
    vNormal = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * mvPosition;
  }
`;

const SHELL_FRAGMENT_SHADER = /* glsl */ `
  uniform float uTime;
  uniform vec3 uPrimaryColor;
  uniform vec3 uSecondaryColor;
  uniform vec3 uRimColor;
  uniform float uIntensity;
  varying vec3 vNormal;
  varying vec3 vViewPos;
  varying float vDisplacement;

  void main() {
    vec3 normal = normalize(vNormal);
    vec3 viewDir = normalize(vViewPos);

    float ndotv = max(dot(normal, viewDir), 0.0);
    float fresnel = pow(1.0 - ndotv, 2.7);

    // Subtle specular reflection & refraction bands for glass depth
    vec3 lightDir = normalize(vec3(-0.45, 0.75, 0.65));
    vec3 halfDir = normalize(lightDir + viewDir);
    float spec = pow(max(dot(normal, halfDir), 0.0), 42.0);

    float shimmer = 0.5 + 0.5 * sin(vDisplacement * 16.0 + uTime * 1.6 + normal.x * 3.0);
    vec3 refracted = mix(uPrimaryColor, uSecondaryColor, shimmer);

    vec3 finalCol = refracted * (0.28 + 0.42 * shimmer);
    finalCol += uRimColor * fresnel * (1.45 + uIntensity * 0.95);
    finalCol += vec3(0.82, 0.93, 1.0) * spec * 0.7;

    // Translucent center so inner luminous core and wireframe lattice show through
    float alpha = clamp(0.14 + fresnel * 0.78 + spec * 0.35 + abs(vDisplacement) * 1.2, 0.12, 0.92);
    gl_FragColor = vec4(finalCol, alpha);
  }
`;

const RING_VERTEX_SHADER = /* glsl */ `
  varying vec2 vUv;
  void main() {
    vUv = uv;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

const RING_FRAGMENT_SHADER = /* glsl */ `
  uniform float uTime;
  uniform float uSpeed;
  uniform vec3 uColor;
  uniform float uOpacity;
  varying vec2 vUv;

  void main() {
    float angle = vUv.x * 6.2831853 + uTime * uSpeed;
    float arc = 0.4 + 0.6 * pow(0.5 + 0.5 * sin(angle * 2.0), 3.0);
    gl_FragColor = vec4(uColor * (0.85 + arc * 0.55), uOpacity * arc);
  }
`;

const HALO_VERTEX_SHADER = /* glsl */ `
  attribute float aScale;
  attribute float aPhase;
  uniform float uTime;
  uniform float uSpeed;
  uniform float uSpread;
  varying float vAlpha;

  void main() {
    float angle = uTime * uSpeed + aPhase;
    vec3 p = position;
    float s = sin(angle * 0.6);
    float c = cos(angle * 0.6);
    p.xz = mat2(c, -s, s, c) * p.xz;
    p *= (1.0 + uSpread * 0.24 * sin(uTime * 1.9 + aPhase));

    vec4 mvPos = modelViewMatrix * vec4(p, 1.0);
    gl_Position = projectionMatrix * mvPos;
    gl_PointSize = aScale * (185.0 / max(1.0, -mvPos.z));
    vAlpha = 0.3 + 0.5 * sin(uTime * 1.6 + aPhase);
  }
`;

const HALO_FRAGMENT_SHADER = /* glsl */ `
  uniform vec3 uColor;
  varying float vAlpha;

  void main() {
    vec2 uv = gl_PointCoord - vec2(0.5);
    float d = length(uv);
    if (d > 0.5) discard;
    float soft = smoothstep(0.5, 0.04, d);
    gl_FragColor = vec4(uColor, soft * vAlpha * 0.78);
  }
`;

interface TargetVisualParams {
  primary: THREE.Color;
  secondary: THREE.Color;
  rim: THREE.Color;
  core: THREE.Color;
  energy: number;
  waveFreq: number;
  intensity: number;
  haloSpeed: number;
  haloSpread: number;
  ringScale: number;
  ringOpacity: number;
}

const STATE_PALETTES: Record<OrbVisualState, TargetVisualParams> = {
  idle: {
    primary: new THREE.Color("#1d4ed8"),
    secondary: new THREE.Color("#6366f1"),
    rim: new THREE.Color("#38bdf8"),
    core: new THREE.Color("#60a5fa"),
    energy: 0.022,
    waveFreq: 1.4,
    intensity: 0.35,
    haloSpeed: 0.2,
    haloSpread: 0.06,
    ringScale: 1.0,
    ringOpacity: 0.34,
  },
  listening: {
    primary: new THREE.Color("#0284c7"),
    secondary: new THREE.Color("#3b82f6"),
    rim: new THREE.Color("#38bdf8"),
    core: new THREE.Color("#7dd3fc"),
    energy: 0.056,
    waveFreq: 2.05,
    intensity: 0.78,
    haloSpeed: 0.46,
    haloSpread: 0.28,
    ringScale: 1.1,
    ringOpacity: 0.58,
  },
  thinking: {
    primary: new THREE.Color("#6d28d9"),
    secondary: new THREE.Color("#2563eb"),
    rim: new THREE.Color("#c084fc"),
    core: new THREE.Color("#a78bfa"),
    energy: 0.072,
    waveFreq: 2.6,
    intensity: 0.94,
    haloSpeed: 1.15,
    haloSpread: 0.36,
    ringScale: 1.14,
    ringOpacity: 0.72,
  },
  speaking: {
    primary: new THREE.Color("#2563eb"),
    secondary: new THREE.Color("#8b5cf6"),
    rim: new THREE.Color("#7dd3fc"),
    core: new THREE.Color("#bae6fd"),
    energy: 0.085,
    waveFreq: 2.35,
    intensity: 1.08,
    haloSpeed: 0.72,
    haloSpread: 0.45,
    ringScale: 1.18,
    ringOpacity: 0.74,
  },
};

function createGlowTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const grad = ctx.createRadialGradient(128, 128, 8, 128, 128, 126);
  grad.addColorStop(0.0, "rgba(125, 211, 252, 0.55)");
  grad.addColorStop(0.32, "rgba(59, 130, 246, 0.26)");
  grad.addColorStop(0.65, "rgba(124, 58, 237, 0.1)");
  grad.addColorStop(1.0, "rgba(5, 8, 20, 0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, 256, 256);
  const tex = new THREE.CanvasTexture(canvas);
  tex.needsUpdate = true;
  return tex;
}

export const AIOrbCanvas: React.FC<AIOrbCanvasProps> = ({
  state,
  audioLevel,
  paused = false,
  className = "",
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<OrbVisualState>(state);
  const audioRef = useRef<number>(audioLevel);
  const pausedRef = useRef<boolean>(paused);
  const [webglUnsupported, setWebglUnsupported] = useState(false);

  stateRef.current = state;
  audioRef.current = Math.max(0, Math.min(1, audioLevel));
  pausedRef.current = paused;

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglUnsupported(true);
      return;
    }

    const width = Math.max(240, container.clientWidth || 480);
    const height = Math.max(240, container.clientHeight || 480);

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    renderer.domElement.style.background = "transparent";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(40, width / height, 0.1, 50);
    camera.position.set(0, 0, 4.75);

    const initialPalette = STATE_PALETTES[stateRef.current];

    // 1. Soft Seamless Ambient Aura Sprite (no rectangular edges)
    const glowTex = createGlowTexture();
    let auraSprite: THREE.Sprite | null = null;
    let auraMat: THREE.SpriteMaterial | null = null;
    if (glowTex) {
      auraMat = new THREE.SpriteMaterial({
        map: glowTex,
        color: initialPalette.rim.clone(),
        transparent: true,
        opacity: 0.72,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      auraSprite = new THREE.Sprite(auraMat);
      auraSprite.scale.set(4.3, 4.3, 1);
      scene.add(auraSprite);
    }

    // 2. Luminous Inner Energy Core
    const coreGeo = new THREE.IcosahedronGeometry(0.54, 4);
    const coreUniforms = {
      uTime: { value: 0 },
      uPulse: { value: 0.02 },
      uCoreColor: { value: initialPalette.core.clone() },
      uAccentColor: { value: initialPalette.secondary.clone() },
      uIntensity: { value: initialPalette.intensity },
    };
    const coreMat = new THREE.ShaderMaterial({
      uniforms: coreUniforms,
      vertexShader: CORE_VERTEX_SHADER,
      fragmentShader: CORE_FRAGMENT_SHADER,
      transparent: true,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const coreMesh = new THREE.Mesh(coreGeo, coreMat);
    scene.add(coreMesh);

    // 3. Internal Holographic Lattice Sphere
    const latticeGeo = new THREE.IcosahedronGeometry(0.84, 2);
    const latticeMat = new THREE.MeshBasicMaterial({
      color: initialPalette.rim.clone(),
      wireframe: true,
      transparent: true,
      opacity: 0.22,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const latticeMesh = new THREE.Mesh(latticeGeo, latticeMat);
    scene.add(latticeMesh);

    // 4. Translucent Holographic Glass Outer Shell
    const shellGeo = new THREE.IcosahedronGeometry(1.12, 5);
    const shellUniforms = {
      uTime: { value: 0 },
      uEnergy: { value: initialPalette.energy },
      uWaveFreq: { value: initialPalette.waveFreq },
      uPrimaryColor: { value: initialPalette.primary.clone() },
      uSecondaryColor: { value: initialPalette.secondary.clone() },
      uRimColor: { value: initialPalette.rim.clone() },
      uIntensity: { value: initialPalette.intensity },
    };
    const shellMat = new THREE.ShaderMaterial({
      uniforms: shellUniforms,
      vertexShader: SHELL_VERTEX_SHADER,
      fragmentShader: SHELL_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
    });
    const shellMesh = new THREE.Mesh(shellGeo, shellMat);
    scene.add(shellMesh);

    // 5. Three Precision Rotating Gyro Rings with Traveling Arc Highlights
    const ringGeo1 = new THREE.TorusGeometry(1.46, 0.009, 12, 110);
    const ringUniforms1 = {
      uTime: { value: 0 },
      uSpeed: { value: 1.2 },
      uColor: { value: initialPalette.rim.clone() },
      uOpacity: { value: initialPalette.ringOpacity },
    };
    const ringMat1 = new THREE.ShaderMaterial({
      uniforms: ringUniforms1,
      vertexShader: RING_VERTEX_SHADER,
      fragmentShader: RING_FRAGMENT_SHADER,
      transparent: true,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const ringMesh1 = new THREE.Mesh(ringGeo1, ringMat1);
    ringMesh1.rotation.set(Math.PI * 0.39, Math.PI * 0.08, 0);
    scene.add(ringMesh1);

    const ringGeo2 = new THREE.TorusGeometry(1.66, 0.007, 10, 110);
    const ringUniforms2 = {
      uTime: { value: 0 },
      uSpeed: { value: -0.95 },
      uColor: { value: initialPalette.secondary.clone() },
      uOpacity: { value: initialPalette.ringOpacity * 0.78 },
    };
    const ringMat2 = new THREE.ShaderMaterial({
      uniforms: ringUniforms2,
      vertexShader: RING_VERTEX_SHADER,
      fragmentShader: RING_FRAGMENT_SHADER,
      transparent: true,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const ringMesh2 = new THREE.Mesh(ringGeo2, ringMat2);
    ringMesh2.rotation.set(-Math.PI * 0.31, Math.PI * 0.24, 0);
    scene.add(ringMesh2);

    const ringGeo3 = new THREE.TorusGeometry(1.86, 0.005, 8, 96);
    const ringUniforms3 = {
      uTime: { value: 0 },
      uSpeed: { value: 0.7 },
      uColor: { value: initialPalette.core.clone() },
      uOpacity: { value: initialPalette.ringOpacity * 0.52 },
    };
    const ringMat3 = new THREE.ShaderMaterial({
      uniforms: ringUniforms3,
      vertexShader: RING_VERTEX_SHADER,
      fragmentShader: RING_FRAGMENT_SHADER,
      transparent: true,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const ringMesh3 = new THREE.Mesh(ringGeo3, ringMat3);
    ringMesh3.rotation.set(Math.PI * 0.14, -Math.PI * 0.36, 0);
    scene.add(ringMesh3);

    // 6. Lightweight Floating Energy Particles (260 particles)
    const particleCount = 260;
    const positions = new Float32Array(particleCount * 3);
    const scales = new Float32Array(particleCount);
    const phases = new Float32Array(particleCount);

    for (let i = 0; i < particleCount; i++) {
      const theta = Math.random() * Math.PI * 2;
      const phi = Math.acos(2 * Math.random() - 1);
      const radius = 1.48 + Math.random() * 0.85;
      positions[i * 3] = radius * Math.sin(phi) * Math.cos(theta);
      positions[i * 3 + 1] = radius * Math.sin(phi) * Math.sin(theta);
      positions[i * 3 + 2] = radius * Math.cos(phi);
      scales[i] = 0.65 + Math.random() * 1.45;
      phases[i] = Math.random() * Math.PI * 2;
    }

    const haloGeo = new THREE.BufferGeometry();
    haloGeo.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    haloGeo.setAttribute("aScale", new THREE.BufferAttribute(scales, 1));
    haloGeo.setAttribute("aPhase", new THREE.BufferAttribute(phases, 1));

    const haloUniforms = {
      uTime: { value: 0 },
      uSpeed: { value: initialPalette.haloSpeed },
      uSpread: { value: initialPalette.haloSpread },
      uColor: { value: initialPalette.rim.clone() },
    };
    const haloMat = new THREE.ShaderMaterial({
      uniforms: haloUniforms,
      vertexShader: HALO_VERTEX_SHADER,
      fragmentShader: HALO_FRAGMENT_SHADER,
      transparent: true,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
    });
    const haloPoints = new THREE.Points(haloGeo, haloMat);
    scene.add(haloPoints);

    const resizeObserver = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.max(200, Math.floor(entry.contentRect.width));
        const h = Math.max(200, Math.floor(entry.contentRect.height));
        camera.aspect = w / h;
        camera.updateProjectionMatrix();
        renderer.setSize(w, h, false);
      }
    });
    resizeObserver.observe(container);

    let rafId = 0;
    let lastTime = performance.now();
    let lastRenderTime = lastTime;
    let elapsed = 0;
    let smoothedAudio = 0;

    const animate = (now: number) => {
      rafId = window.requestAnimationFrame(animate);
      if (pausedRef.current || document.hidden) {
        lastTime = now;
        lastRenderTime = now;
        return;
      }

      const currentState = stateRef.current;
      const rawAudio = audioRef.current;
      // Throttle idle rendering to ~24fps to conserve laptop CPU/GPU/battery
      if (currentState === "idle" && rawAudio < 0.02 && now - lastRenderTime < 40) {
        return;
      }
      lastRenderTime = now;

      const dt = Math.min(0.05, (now - lastTime) / 1000);
      lastTime = now;
      elapsed += dt;

      const target = STATE_PALETTES[currentState];
      smoothedAudio += (rawAudio - smoothedAudio) * 0.24;

      const audioBoost =
        currentState === "speaking"
          ? smoothedAudio * 0.14
          : currentState === "listening"
            ? smoothedAudio * 0.1
            : 0;

      coreUniforms.uTime.value = elapsed;
      coreUniforms.uPulse.value = 0.015 + (currentState === "thinking" ? 0.026 : smoothedAudio * 0.05);
      coreUniforms.uIntensity.value += (target.intensity + smoothedAudio * 0.55 - coreUniforms.uIntensity.value) * 0.08;
      coreUniforms.uCoreColor.value.lerp(target.core, 0.07);
      coreUniforms.uAccentColor.value.lerp(target.secondary, 0.07);

      shellUniforms.uTime.value = elapsed;
      shellUniforms.uEnergy.value += (target.energy + audioBoost - shellUniforms.uEnergy.value) * 0.09;
      shellUniforms.uWaveFreq.value += (target.waveFreq - shellUniforms.uWaveFreq.value) * 0.06;
      shellUniforms.uIntensity.value = coreUniforms.uIntensity.value;
      shellUniforms.uPrimaryColor.value.lerp(target.primary, 0.07);
      shellUniforms.uSecondaryColor.value.lerp(target.secondary, 0.07);
      shellUniforms.uRimColor.value.lerp(target.rim, 0.07);

      latticeMat.color.lerp(target.rim, 0.07);
      latticeMat.opacity = 0.16 + (currentState === "thinking" ? 0.16 : smoothedAudio * 0.18);
      latticeMesh.rotation.y -= dt * (currentState === "thinking" ? 0.65 : 0.2);
      latticeMesh.rotation.x += dt * 0.12;

      const coreTargetScale =
        1 +
        Math.sin(elapsed * (currentState === "thinking" ? 3.2 : 1.6)) * 0.04 +
        smoothedAudio * (currentState === "speaking" ? 0.24 : 0.14);
      coreMesh.scale.setScalar(coreMesh.scale.x + (coreTargetScale - coreMesh.scale.x) * 0.18);

      const shellTargetScale = 1 + smoothedAudio * (currentState === "speaking" ? 0.1 : 0.05);
      shellMesh.scale.setScalar(shellMesh.scale.x + (shellTargetScale - shellMesh.scale.x) * 0.14);
      shellMesh.rotation.y += dt * (currentState === "thinking" ? 0.48 : 0.16);
      shellMesh.rotation.x = Math.sin(elapsed * 0.45) * 0.08;

      const ringTargetScale = target.ringScale + smoothedAudio * 0.14;
      const nextRingScale = ringMesh1.scale.x + (ringTargetScale - ringMesh1.scale.x) * 0.11;
      ringMesh1.scale.setScalar(nextRingScale);
      ringMesh2.scale.setScalar(nextRingScale * 1.02);
      ringMesh3.scale.setScalar(nextRingScale * 1.04);

      const speedMult = currentState === "thinking" ? 2.4 : currentState === "speaking" ? 1.5 : 1.0;
      ringMesh1.rotation.z += dt * 0.22 * speedMult;
      ringMesh2.rotation.z -= dt * 0.17 * speedMult;
      ringMesh3.rotation.y += dt * 0.14 * speedMult;

      ringUniforms1.uTime.value = elapsed;
      ringUniforms2.uTime.value = elapsed;
      ringUniforms3.uTime.value = elapsed;
      ringUniforms1.uColor.value.lerp(target.rim, 0.07);
      ringUniforms2.uColor.value.lerp(target.secondary, 0.07);
      ringUniforms3.uColor.value.lerp(target.core, 0.07);
      ringUniforms1.uOpacity.value += (target.ringOpacity + smoothedAudio * 0.28 - ringUniforms1.uOpacity.value) * 0.09;
      ringUniforms2.uOpacity.value = ringUniforms1.uOpacity.value * 0.78;
      ringUniforms3.uOpacity.value = ringUniforms1.uOpacity.value * 0.52;

      haloUniforms.uTime.value = elapsed;
      haloUniforms.uSpeed.value += (target.haloSpeed - haloUniforms.uSpeed.value) * 0.06;
      haloUniforms.uSpread.value += (target.haloSpread + smoothedAudio * 0.45 - haloUniforms.uSpread.value) * 0.09;
      haloUniforms.uColor.value.lerp(target.rim, 0.07);

      if (auraSprite && auraMat) {
        auraMat.color.lerp(target.rim, 0.06);
        const auraScale = 4.2 + smoothedAudio * 0.7 + Math.sin(elapsed * 1.4) * 0.12;
        auraSprite.scale.set(auraScale, auraScale, 1);
        auraMat.opacity = 0.58 + (currentState === "idle" ? 0.06 : 0.18 + smoothedAudio * 0.22);
      }

      renderer.render(scene, camera);
    };

    rafId = window.requestAnimationFrame(animate);

    return () => {
      window.cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      glowTex?.dispose();
      auraMat?.dispose();
      coreGeo.dispose();
      coreMat.dispose();
      latticeGeo.dispose();
      latticeMat.dispose();
      shellGeo.dispose();
      shellMat.dispose();
      ringGeo1.dispose();
      ringMat1.dispose();
      ringGeo2.dispose();
      ringMat2.dispose();
      ringGeo3.dispose();
      ringMat3.dispose();
      haloGeo.dispose();
      haloMat.dispose();
      renderer.dispose();
      if (renderer.domElement.parentElement === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, []);

  if (webglUnsupported) {
    return (
      <div
        data-testid="ai-orb-fallback"
        data-orb-state={state}
        className={`relative flex items-center justify-center ${className}`}
      >
        <div
          className="relative flex h-56 w-56 items-center justify-center rounded-full transition-all duration-500"
          style={{
            transform: `scale(${1 + audioLevel * 0.12})`,
            background:
              state === "thinking"
                ? "radial-gradient(circle at 38% 35%, rgba(167,139,250,0.45), rgba(37,99,235,0.22) 55%, rgba(5,8,20,0) 85%)"
                : state === "speaking"
                  ? "radial-gradient(circle at 38% 35%, rgba(125,211,252,0.5), rgba(99,102,241,0.24) 55%, rgba(5,8,20,0) 85%)"
                  : "radial-gradient(circle at 38% 35%, rgba(96,165,250,0.42), rgba(29,78,216,0.2) 55%, rgba(5,8,20,0) 85%)",
            boxShadow:
              "0 0 70px rgba(56, 189, 248, 0.24), inset 0 0 36px rgba(147, 197, 253, 0.25)",
          }}
        >
          <div className="h-24 w-24 rounded-full bg-gradient-to-br from-sky-300/70 via-blue-500/50 to-violet-600/40 blur-sm" />
        </div>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      data-testid="ai-orb-canvas"
      data-orb-state={state}
      className={`relative h-full w-full select-none bg-transparent ${className}`}
    />
  );
};
