import * as THREE from './vendor/three.module.min.js';
import { OrbitControls } from './vendor/OrbitControls.js';

const colors = { IfcWall: 0xc9d4e5, IfcWallStandardCase: 0xc9d4e5, IfcDoor: 0xb88c72,
  IfcWindow: 0x63bed1, IfcSpace: 0x7195da, IfcSlab: 0x75849c };

for (const host of document.querySelectorAll('[data-viewer]')) initialize(host).catch(error => {
  host.querySelector('[role="status"]').textContent = `3D view unavailable: ${error.message}. Model tables and estimates remain available.`;
  host.dataset.state = 'error';
});

async function initialize(host) {
  const response = await fetch(host.dataset.src);
  if (!response.ok) throw new Error(`geometry request failed (${response.status})`);
  const data = await response.json();
  const panel = host.closest('.viewer-panel') || host.parentElement;
  const loading = host.querySelector('[role="status"]');
  if (!data.meshes.length && !data.surfaces.length) {
    loading.textContent = 'No readable geometry in this model. Review the model data notes below.';
    host.dataset.state = 'empty';
    return;
  }
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x121e30);
  const camera = new THREE.PerspectiveCamera(38, 1, .01, 10000);
  camera.up.set(0, 0, 1);
  const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.prepend(renderer.domElement);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  const ambient = new THREE.HemisphereLight(0xe5f2ff, 0x56627a, 2.5);
  ambient.position.set(0, 0, 20);
  scene.add(ambient);
  const sun = new THREE.DirectionalLight(0xffffff, 3);
  sun.position.set(-8, -6, 14);
  scene.add(sun);
  const model = new THREE.Group();
  scene.add(model);
  const solids = [], overlays = [];
  const box = new THREE.Box3();
  const addMesh = (geometry, info, overlay = false) => {
    geometry.computeVertexNormals();
    const material = new THREE.MeshStandardMaterial({ color: colors[info.type] || 0x9ba9bc,
      roughness: .7, metalness: .05, side: THREE.DoubleSide,
      transparent: true, opacity: info.type === 'IfcSpace' ? .18 : 1,
      polygonOffset: overlay, polygonOffsetFactor: -2, polygonOffsetUnits: -2 });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.userData = info;
    model.add(mesh);
    (overlay ? overlays : solids).push(mesh);
    if (!overlay && info.type !== 'IfcSpace') {
      const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 25),
        new THREE.LineBasicMaterial({ color: 0x34445f, transparent: true, opacity: .45 }));
      mesh.add(edges);
    }
    box.expandByObject(mesh);
    return mesh;
  };
  for (const item of data.meshes) {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.Float32BufferAttribute(item.positions, 3));
    geometry.setIndex(item.indices);
    addMesh(geometry, item);
  }
  for (const item of data.surfaces) {
    let shape;
    if (item.type === 'wall_faces') {
      // Splitting at opening boundaries also handles doors that touch a face edge.
      const xs = [...new Set([0, item.width, ...item.holes.flatMap(h => [h.x, h.x + h.width])])].sort((a,b) => a-b);
      const ys = [...new Set([0, item.height, ...item.holes.flatMap(h => [h.y, h.y + h.height])])].sort((a,b) => a-b);
      const vertices = [];
      const point = (x,y) => [item.origin[0] + x*item.direction[0], item.origin[1] + x*item.direction[1], item.origin[2]+y];
      for (let x = 0; x < xs.length-1; x++) for (let y = 0; y < ys.length-1; y++) {
        const mx = (xs[x]+xs[x+1])/2, my = (ys[y]+ys[y+1])/2;
        if (item.holes.some(h => mx > h.x && mx < h.x+h.width && my > h.y && my < h.y+h.height)) continue;
        const a=point(xs[x],ys[y]), b=point(xs[x+1],ys[y]), c=point(xs[x+1],ys[y+1]), d=point(xs[x],ys[y+1]);
        vertices.push(...a,...b,...c,...a,...c,...d);
      }
      shape = new THREE.BufferGeometry();
      shape.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
    } else {
      const outline = new THREE.Shape(item.polygon.map(([x,y]) => new THREE.Vector2(x,y)));
      shape = new THREE.ShapeGeometry(outline);
      shape.translate(0,0,item.z);
    }
    addMesh(shape, item, true);
  }
  const center = box.getCenter(new THREE.Vector3());
  const size = box.getSize(new THREE.Vector3());
  const radius = Math.max(size.x, size.y, size.z, 1);
  const grid = new THREE.GridHelper(radius*2, 20, 0x40516a, 0x27364b);
  grid.rotation.x = Math.PI/2;
  grid.position.set(center.x, center.y, box.min.z-.035);
  scene.add(grid);
  controls.target.copy(center);
  controls.maxDistance = radius * 15;
  controls.minDistance = radius * .08;
  camera.far = radius * 100;
  const reset = () => {
    controls.target.copy(center);
    camera.position.copy(center).add(new THREE.Vector3(radius*.95,-radius*1.2,radius*1.05));
    camera.updateProjectionMatrix();
    controls.update();
  };
  reset();
  let mode = 'model', selected = null, activeLine = null;
  const picker = panel.querySelector('[data-element]');
  const selection = panel.querySelector('[data-selection]');
  const rooms = panel.querySelector('[data-rooms]');
  const ceilings = panel.querySelector('[data-ceilings]');
  const setInfo = (title, detail) => {
    if (!selection) return;
    selection.replaceChildren();
    const strong = document.createElement('strong'), text = document.createElement('span');
    strong.textContent = title;
    text.textContent = detail;
    selection.append(strong, text);
  };
  if (picker) {
    const entries = data.meshes.length ? data.meshes : data.surfaces;
    for (const item of entries) {
      const option = document.createElement('option');
      option.value = item.id;
      option.textContent = `${item.name} · ${item.type}`;
      picker.append(option);
    }
    picker.addEventListener('change', () => select(picker.value));
  }
  function update() {
    const ids = new Set(activeLine ? data.lines[activeLine].surface_ids : data.trades[mode] || []);
    const sourceIds = new Set(activeLine ? data.lines[activeLine].source_ids : []);
    for (const mesh of solids) {
      const room = mesh.userData.type === 'IfcSpace';
      mesh.visible = !room || !!rooms?.checked || selected === mesh.userData.id;
      const highlight = mesh.userData.id === selected || sourceIds.has(mesh.userData.id);
      mesh.material.color.setHex(highlight ? 0x85b7ff : colors[mesh.userData.type] || 0x9ba9bc);
      mesh.material.emissive.setHex(highlight ? 0x183658 : 0x000000);
      mesh.material.opacity = room ? .16 : (mode !== 'model' || activeLine) ? .22 : 1;
      mesh.material.depthWrite = !room && mesh.material.opacity === 1;
    }
    for (const mesh of overlays) {
      const chosen = ids.has(mesh.userData.id);
      mesh.visible = (chosen && (mesh.userData.type !== 'ceilings' || !!ceilings?.checked)) || selected === mesh.userData.id;
      mesh.material.color.setHex(mode === 'drywall' ? 0xb5a0ff : 0x53d6c1);
      mesh.material.opacity = .86;
      mesh.material.depthWrite = true;
    }
    host.dataset.mode = mode;
    host.dataset.highlightedSurfaces = JSON.stringify([...ids]);
    host.dataset.selected = selected || '';
    panel.querySelectorAll('[data-mode]').forEach(button => button.setAttribute('aria-pressed', button.dataset.mode === mode ? 'true' : 'false'));
  }
  function select(id) {
    selected = id || null;
    const item = [...data.meshes, ...data.surfaces].find(item => item.id === id);
    if (picker) picker.value = id;
    if (item) setInfo(item.name, `${item.type} · ${item.source_ids?.join(', ') || item.id}`);
    update();
  }
  panel.querySelectorAll('[data-mode]').forEach(button => button.addEventListener('click', () => {
    mode = button.dataset.mode;
    activeLine = null;
    selected = null;
    if (picker) picker.value = '';
    document.querySelectorAll('[data-highlight-line]').forEach(b => b.setAttribute('aria-pressed', 'false'));
    setInfo(mode === 'model' ? 'Source model' : `${mode === 'paint' ? 'Paint' : 'Drywall'} takeoff`,
      mode === 'model' ? 'Select an element to see its source ID.' : `${data.trades[mode].length} measured surfaces. Toggle ceiling overlays to inspect rooms from above.`);
    update();
  }));
  for (const checkbox of [rooms, ceilings]) checkbox?.addEventListener('change', update);
  panel.querySelector('[data-reset]')?.addEventListener('click', reset);
  document.querySelectorAll('[data-highlight-line]').forEach(button => button.addEventListener('click', () => {
    const key = button.dataset.highlightLine;
    if (!data.lines[key]) return;
    activeLine = key;
    mode = data.lines[key].trade;
    selected = null;
    if (picker) picker.value = '';
    if (ceilings) ceilings.checked = true;
    setInfo(data.lines[key].name, `${data.lines[key].surface_ids.length} source surfaces · ${data.lines[key].source_ids.length} IFC elements. ${data.lines[key].surface_ids.length ? 'Highlighted in the model.' : 'No surfaces used by this line with the current rules.'}`);
    document.querySelectorAll('[data-highlight-line]').forEach(b => b.setAttribute('aria-pressed', b === button ? 'true' : 'false'));
    update();
    host.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }));
  const raycaster = new THREE.Raycaster(), pointer = new THREE.Vector2();
  let down = null;
  renderer.domElement.addEventListener('pointerdown', e => { down = [e.clientX,e.clientY]; });
  renderer.domElement.addEventListener('click', e => {
    if (down && Math.hypot(e.clientX-down[0],e.clientY-down[1]) > 5) return;
    const rect = renderer.domElement.getBoundingClientRect();
    pointer.set((e.clientX-rect.left)/rect.width*2-1, -(e.clientY-rect.top)/rect.height*2+1);
    raycaster.setFromCamera(pointer,camera);
    const hit = raycaster.intersectObjects([...overlays,...solids].filter(m => m.visible), false)[0];
    if (hit) select(hit.object.userData.id);
  });
  host.addEventListener('keydown', event => {
    if (!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','+','-','='].includes(event.key)) return;
    event.preventDefault();
    const offset = camera.position.clone().sub(controls.target);
    const spherical = new THREE.Spherical().setFromVector3(new THREE.Vector3(offset.x,offset.z,offset.y));
    if (event.key === 'ArrowLeft') spherical.theta -= .12;
    if (event.key === 'ArrowRight') spherical.theta += .12;
    if (event.key === 'ArrowUp') spherical.phi -= .12;
    if (event.key === 'ArrowDown') spherical.phi += .12;
    if (event.key === '+' || event.key === '=') spherical.radius *= .9;
    if (event.key === '-') spherical.radius *= 1.1;
    spherical.makeSafe();
    const next = new THREE.Vector3().setFromSpherical(spherical);
    camera.position.copy(controls.target).add(new THREE.Vector3(next.x,next.z,next.y));
    controls.update();
  });
  const resize = () => {
    camera.aspect = host.clientWidth/host.clientHeight;
    camera.updateProjectionMatrix();
    renderer.setSize(host.clientWidth,host.clientHeight);
  };
  new ResizeObserver(resize).observe(host);
  resize();
  update();
  loading.hidden = true;
  host.dataset.state = 'ready';
  const label = panel.querySelector('[data-geometry-label]');
  if (label) label.textContent = data.meshes.length ? `${data.meshes.length} IFC elements · real geometry` : 'Derived takeoff surfaces · JSON model';
  const notes = panel.querySelector('[data-geometry-notes]');
  if (notes) notes.textContent = [data.message,...data.issues].filter(Boolean).join(' ');
  // JSON carries no source mesh: show its explicitly labelled derived surfaces immediately.
  if (!data.meshes.length) {
    mode = 'drywall';
    update();
  }
  function frame() {
    if (!host.isConnected) { renderer.dispose(); return; }
    requestAnimationFrame(frame);
    controls.update();
    renderer.render(scene,camera);
  }
  frame();
}
