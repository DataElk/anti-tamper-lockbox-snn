import { useFrame, useLoader } from "@react-three/fiber";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import * as T from "three";
import { useMemo, useRef } from "react";
import { useStation } from "./store";
import { motion } from "./motion";
import { pose, review, transport } from "./take";

export function Disc() {
  const floor = useRef<T.Group>(null!);
  const cloud = useRef<T.ShaderMaterial>(null!);
  const shadow = useRef<T.ShaderMaterial>(null!);
  const points = useMemo(() => {
    const geom = new T.BufferGeometry();
    const xyz = [];
    // 56 evenly spaced rings about 10k dots in one draw
    for (let ring = 1; ring <= 56; ring++) {
      const count = Math.round(2 * Math.PI * ring);
      for (let i = 0; i < count; i++) {
        const a = (2 * Math.PI * i) / count;
        xyz.push(0.0029 * ring * Math.cos(a), 0, 0.0029 * ring * Math.sin(a));
      }
    }
    geom.setAttribute("position", new T.Float32BufferAttribute(xyz, 3));
    return geom;
  }, []);
  const initial = useMemo(
    () => ({
      clock: { value: 0 },
      dispersion: { value: 0 },
      reveal: { value: 0 },
      contact: { value: 0 },
      pixel: { value: 1 },
    }),
    [],
  );
  useFrame(({ clock, gl, camera }) => {
    const field = review ? pose : motion;
    floor.current.visible = field.opacity > 0;
    shadow.current.uniforms.contact.value = field.opacity;
    const uniforms = cloud.current.uniforms;
    if (transport.recording) pose.clock = clock.elapsedTime;
    uniforms.clock.value = review ? pose.clock : clock.elapsedTime;
    uniforms.contact.value = field.opacity;
    uniforms.reveal.value = field.reveal;
    uniforms.dispersion.value = field.dispersion;
    uniforms.pixel.value =
      gl.getPixelRatio() * T.MathUtils.clamp(camera.zoom / 2700, 0.75, 1.45);
  });
  return (
    <group ref={floor}>
      <mesh rotation-x={-Math.PI / 2} position-y={-0.00035}>
        <planeGeometry args={[0.25, 0.22]} />
        <shaderMaterial
          ref={shadow}
          uniforms={initial}
          transparent
          depthWrite={false}
          vertexShader={`varying vec2 p;void main(){
 p=position.xy;
 gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);
 }`}
          fragmentShader={`uniform float contact;varying vec2 p;void main(){
 vec2 q=abs(p)-vec2(.052,.035);
 float d=length(max(q,vec2(0.)))-.005;
 gl_FragColor=vec4(.005,.006,.01,.9*contact*(1.-smoothstep(-.008,.02,d)));
 }`}
        />
      </mesh>
      <points geometry={points}>
        <shaderMaterial
          transparent
          depthWrite={false}
          ref={cloud}
          uniforms={initial}
          vertexShader={`
 uniform float clock,dispersion,reveal,contact,pixel;
 varying float alpha,force,wave;
 void main(){
 float d=length(position.xz)/.1624;
 wave=pow(.5+.5*cos(23.*d-2.1*clock),3.);
 float front=.20+1.05*dispersion;
 force=smoothstep(0.,.11,dispersion)*(1.-smoothstep(.0,.18,abs(d-front)));
 float emerge=1.-smoothstep(.17+.83*reveal,.37+.83*reveal,d);
 float edge=1.-smoothstep(.72,1.,d);
 float shadow=smoothstep(0.,.018,length(max(abs(position.xz)-vec2(.055,.038),vec2(0.))));
 alpha=emerge*edge*shadow*contact*(.56+.38*wave+.38*force);
 vec3 p=position;
 p.xz*=.73+.27*reveal+.19*dispersion+.075*force;
 p.y+=force*.003;
 gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.);
 gl_PointSize=pixel*(2.05+wave*.55+force*1.4);
 }`}
          fragmentShader={`
 varying float alpha,force,wave;
 void main(){
 float disc=1.-smoothstep(.24,.5,length(gl_PointCoord-.5));
 vec3 cold=mix(vec3(.51,.62,.72),vec3(.77,.88,1.),wave);
 gl_FragColor=vec4(mix(cold,vec3(.72,1.,.92),force),disc*alpha);
 }`}
        />
      </points>
    </group>
  );
}

// ortho camera always looks straight down minus z in view space
const ghostVertex = `
  varying vec3 eyeNormal;
  varying vec3 local;
  void main(){
    eyeNormal = normalMatrix * normal;
    local = position;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.);
  }`;
const ghostFragment = `
  varying vec3 eyeNormal;
  varying vec3 local;
  uniform float lid;
  void main(){
    vec3 n = normalize(eyeNormal);
    float facing = clamp(abs(n.z),0.,1.);
    float rim = pow(1. - facing, 3.8);
    float key = max(0., dot(n,normalize(vec3(-.48,.84,.24))));
    float height = smoothstep(0.,.042,local.y);
    vec3 body = mix(vec3(.034,.071,.088),vec3(.135,.255,.30),.28*height + .52*key);
    vec3 ice = vec3(.70,.93,1.);
    // subtle surface dots stuck to the box geometry
    vec2 uv = vec2(local.x + local.z*.35,local.y + .55*local.z) * 710.;
    float hit = 1. - smoothstep(.06,.28,length(fract(uv)-.5));
    float detail = hit * (1.-smoothstep(.35,.96,length(fwidth(uv))));
    vec3 rgb = body + ice*(1.52*rim + .14*detail + .034*lid);
    gl_FragColor = vec4(rgb, .68 + .30*rim + .06*key);
  }`;

function Shell({
  geometry,
  lid = false,
}: {
  geometry: T.BufferGeometry;
  lid?: boolean;
}) {
  const edges = useMemo(() => new T.EdgesGeometry(geometry, 28), [geometry]);
  const uniforms = useMemo(() => ({ lid: { value: lid ? 1 : 0 } }), [lid]);
  return (
    <>
      {/* draw depth first so inner walls dont stack up too bright */}
      <lineSegments geometry={edges} renderOrder={1}>
        <lineBasicMaterial
          color="#9ad9ea"
          transparent
          opacity={0.2}
          depthWrite={false}
        />
      </lineSegments>
      <mesh geometry={geometry} renderOrder={2}>
        <meshBasicMaterial
          transparent
          colorWrite={false}
          depthWrite
          polygonOffset
          polygonOffsetFactor={1}
          polygonOffsetUnits={1}
        />
      </mesh>
      <mesh geometry={geometry} renderOrder={3}>
        <shaderMaterial
          uniforms={uniforms}
          vertexShader={ghostVertex}
          fragmentShader={ghostFragment}
          transparent
          depthWrite={false}
        />
      </mesh>
      <lineSegments geometry={edges} renderOrder={4}>
        <lineBasicMaterial
          color="#cdf6ff"
          transparent
          opacity={0.72}
          depthWrite={false}
        />
      </lineSegments>
    </>
  );
}

export function Assembly() {
  const glb = useLoader(GLTFLoader, "/models/lockbox.glb");
  const cover = useRef<T.Group>(null!);
  useFrame((_, dt) => {
    const open = useStation.getState().s.latch === true;
    const h = T.MathUtils.damp(
      cover.current.rotation.x,
      open ? -1.35 : 0,
      17,
      dt,
    );
    if (transport.recording) pose.lid = h;
    cover.current.rotation.x = review ? pose.lid : h;
  });
  return (
    <>
      <Shell
        geometry={(glb.scene.getObjectByName("base") as T.Mesh).geometry}
      />
      {/* lid hinge position in meters */}
      <group ref={cover} position={[0, 0.045, -0.0568]}>
        <group position={[0, -0.045, 0.0568]}>
          <Shell
            lid
            geometry={(glb.scene.getObjectByName("lid") as T.Mesh).geometry}
          />
        </group>
      </group>
    </>
  );
}
