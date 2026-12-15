"""Build the project learning module inside the original native Vue platform."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess

from workbench.common import ROOT, SOURCE, WEB_URL


def patch_frontend(frontend=None):
    frontend = Path(frontend or SOURCE / "frontend")
    target = frontend / "src/project-studio"
    (target / "src").mkdir(parents=True, exist_ok=True)
    for file in (ROOT / "workbench/studio-ui/src").iterdir():
        if file.suffix in {".vue", ".ts"}:
            shutil.copyfile(file, target / "src" / file.name)
    (target / "atlas").mkdir(exist_ok=True)
    for name in ("AtlasScene.ts", "atlasModel.ts"):
        shutil.copyfile(ROOT / "workbench/frontend" / name, target / "atlas" / name)
    shutil.copyfile(ROOT / "workbench/studio-ui/src/studio.css", target / "studio.css")
    view = frontend / "src/views/project"
    view.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "workbench/frontend/ProjectWorkspace.vue", view / "ProjectWorkspace.vue")
    router = frontend / "src/router/index.ts"
    text = router.read_text(encoding="utf-8")
    old = '''      component: () => import("../views/atlas/KnowledgeAtlas.vue"),
      meta: { requiresInit: true, requiresAuth: true }'''
    new = '''      redirect: "/platform/project/network",
      meta: { requiresInit: true, requiresAuth: true }'''
    if old in text:
        text = text.replace(old, new, 1)
    if 'name: "projectWorkspace"' not in text:
        anchor = '      children: [\n'
        if text.count(anchor) != 1:
            raise RuntimeError("Review upstream native router before project integration")
        text = text.replace(anchor, anchor + '''        {
          path: "project/:section(topics|network|learning|library|review|chat)?",
          name: "projectWorkspace",
          component: () => import("../views/project/ProjectWorkspace.vue"),
          meta: { requiresInit: true, requiresAuth: true }
        },
''', 1)
    if 'path: "atlas",' not in text and 'name: "projectAtlas"' not in text:
        anchor = '      children: [\n'
        text = text.replace(anchor, anchor + '''        {
          path: "atlas",
          redirect: "/platform/project/network",
          meta: { requiresInit: true, requiresAuth: true }
        },
''', 1)
    router.write_text(text, encoding="utf-8", newline="\n")
    store = frontend / "src/stores/menu.ts"
    text = store.read_text(encoding="utf-8")
    if "path: 'atlas'" not in text:
        anchor = "    { title: '', titleKey: 'menu.knowledgeBase', icon: 'zhishiku', path: 'knowledge-bases' },"
        if text.count(anchor) != 1:
            raise RuntimeError("Review upstream native menu before adding the graph")
        text = text.replace(anchor, "    { title: '3D 知识大脑', icon: 'zhishiku', path: 'atlas' },\n" + anchor, 1)
    if "path: 'project/learning'" not in text:
        anchor = "    { title: '3D 知识大脑', icon: 'zhishiku', path: 'atlas' },"
        if text.count(anchor) != 1:
            raise RuntimeError("Review upstream native menu before project integration")
        text = text.replace(anchor, anchor + "\n    { title: '持续学习', icon: 'automation', path: 'project/learning' },\n    { title: '项目知识', icon: 'zhishiku', path: 'project/topics' },", 1)
    store.write_text(text, encoding="utf-8", newline="\n")
    menu = frontend / "src/components/menu.vue"
    text = menu.read_text(encoding="utf-8")
    if "'project/learning'" not in text:
        anchor = "new Set(['creatChat',"
        if text.count(anchor) != 1:
            raise RuntimeError("Review native menu navigation before project integration")
        text = text.replace("new Set(['creatChat', 'atlas',", anchor, 1)
        text = text.replace(anchor, "new Set(['creatChat', 'project/learning', 'project/topics', 'atlas',", 1)
    if "case 'project/topics':" not in text:
        anchor = "    switch (itemPath) {\n"
        if text.count(anchor) != 1:
            raise RuntimeError("Review native menu selection before project integration")
        text = text.replace(anchor, anchor + """        case 'atlas':
            return currentRoute === 'projectWorkspace' && (route.params.section || 'network') === 'network';
        case 'project/learning':
            return currentRoute === 'projectWorkspace' && route.params.section === 'learning';
        case 'project/topics':
            return currentRoute === 'projectWorkspace' && ['topics', 'library', 'review', 'chat'].includes(String(route.params.section));
""", 1)
    menu.write_text(text, encoding="utf-8", newline="\n")
    return target


def patch_backend(source=None):
    source = Path(source or SOURCE)
    router = source / "internal/router"
    for name in ("project_studio.go", "project_studio_test.go",
                 "project_workspace_frame.go", "project_workspace_frame_test.go"):
        shutil.copyfile(ROOT / "workbench/patches" / name, router / name)
    file = router / "router.go"
    text = file.read_text(encoding="utf-8")
    if "serveProjectStudio(r, params.UserService)" not in text:
        anchor = "\tr.Use(middleware.Auth(params.TenantService, params.UserService, params.TenantMemberService, params.TenantAPIKeyService, params.Config))"
        if text.count(anchor) != 1:
            raise RuntimeError("Review native authentication before project integration")
        text = text.replace(anchor, anchor + "\n\n\t// Local project extension inherits native user authentication.\n\tserveProjectStudio(r, params.UserService)", 1)
    file.write_text(text, encoding="utf-8", newline="\n")

    static = router / "static.go"
    text = static.read_text(encoding="utf-8")
    frame_policy = '\t\tsetProjectWorkspaceFramePolicy(c)'
    if frame_policy not in text:
        anchor = ('\t\tc.Header("X-Frame-Options", "SAMEORIGIN")\n'
                  '\t\tc.Header("Content-Security-Policy", "frame-ancestors \'self\'")\n')
        if text.count(anchor) != 1:
            raise RuntimeError("Review the native SPA framing policy before integrating Harness")
        text = text.replace(anchor, "")
        anchor = '\t\tsetFrontendCacheHeaders(c.Writer, "/index.html")'
        if text.count(anchor) != 1:
            raise RuntimeError("Review the native SPA fallback before integrating Harness")
        text = text.replace(anchor, frame_policy + "\n" + anchor, 1)
        # Apply the existing policy to direct static-file requests.
        anchor = '\t\t\tsetFrontendCacheHeaders(c.Writer, path)'
        if text.count(anchor) != 1:
            raise RuntimeError("Review the native static routes before integrating Harness")
        text = text.replace(anchor, ('\t\t\tc.Header("X-Frame-Options", "SAMEORIGIN")\n'
                                    '\t\t\tc.Header("Content-Security-Policy", "frame-ancestors \'self\'")\n'
                                    + anchor), 1)
        static.write_text(text, encoding="utf-8", newline="\n")


def build(node, desktop_output=None):
    node = Path(node).resolve()
    version = subprocess.check_output([str(node), "--version"], text=True).strip()
    if int(version.lstrip("v").split(".")[0]) < 22:
        raise ValueError("Node.js 22+ is required")
    frontend = SOURCE / "frontend"
    loader = frontend / "node_modules/rollup/dist/native.js"
    original = loader.with_name("native.windows-original.js")
    if original.exists():
        shutil.copyfile(original, loader)
    shutil.copyfile(ROOT / "workbench/frontend/copy-pdfjs-wasm.mjs", frontend / "scripts/copy-pdfjs-wasm.mjs")
    patch_frontend(frontend)
    subprocess.run([str(node), str(ROOT / "workbench/frontend/scope-project-css.mjs")], cwd=frontend, check=True)
    # Check the extension and its actual native dependencies before publishing.
    shutil.copyfile(ROOT / "workbench/frontend/tsconfig.project.json", frontend / "tsconfig.project.json")
    shutil.copyfile(ROOT / "workbench/frontend/vite.project.config.mjs", frontend / "vite.project.config.mjs")
    shutil.copyfile(ROOT / "workbench/frontend/build-project.mjs", frontend / "build-project.mjs")
    subprocess.run([str(node), "node_modules/vue-tsc/bin/vue-tsc.js", "-p", "tsconfig.project.json", "--noEmit"], cwd=frontend, check=True)
    if desktop_output is not None:
        target = Path(desktop_output).resolve()
        if target.exists() and any(target.iterdir()):
            raise RuntimeError("Desktop asset output must be an empty directory")
        environment = {**os.environ, "VITE_YIGE_KNOWLEDGE_COMPANY": "1"}
        subprocess.run([str(node), "node_modules/vite/bin/vite.js", "build", "--config", "vite.project.config.mjs",
                        "--outDir", str(target)], cwd=frontend, env=environment, check=True)
        if not (target / "index.html").is_file():
            raise RuntimeError("Desktop frontend entry not generated")
        return {"status": "built", "ui": "desktop native knowledge workspace", "output": str(target)}
    from workbench.atlas import build_frontend
    os.environ["VITE_YIGE_KNOWLEDGE_COMPANY"] = "1"
    build_frontend(str(node), runner="build-project.mjs")
    return {"status": "built", "ui": "native company knowledge workspace", "url": WEB_URL}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--node", required=True)
    parser.add_argument("--desktop-output")
    args = parser.parse_args()
    print(json.dumps(build(args.node, args.desktop_output)))
