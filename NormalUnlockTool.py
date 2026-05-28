# -*- coding: utf-8 -*-
# ================================================================
#  NormalUnlockTool  -  法线解锁工具
#  v1.1  -  by xiaota
# ----------------------------------------------------------------
#  区块1: 锁定 / 解锁法线 (解锁支持从法线反推软硬边拓扑)
#  区块2: 二面角软硬边 (实时预览, 历史节点机制)
#  区块3: 检查可视化 (法线/软硬边显示开关 + 选择硬边)
# ================================================================

import maya.cmds as cmds
import maya.api.OpenMaya as om2

__version__ = "1.2.0"

WINDOW_ID    = "SGNormalUnlockToolWin"
WINDOW_TITLE = "法线解锁工具"
LOG_TAG      = "[NormalUnlockTool]"
UNDO_PREFIX  = "NormalUnlockTool_"

# UI 常量
W_WIN         = 320
BTN_H_PRIMARY = 34
BTN_H         = 24
COL_PRIMARY   = (0.30, 0.55, 0.30)   # 主操作绿
COL_CANCEL    = (0.50, 0.30, 0.30)   # 还原/锁定红
COL_TOGGLE    = (0.36, 0.36, 0.36)   # 开关按钮灰

# 法线断开判定阈值 (cos 值, 越接近 1 越严格)
DOT_THRESHOLD_DEFAULT = 0.9998

# 预览状态 (二面角实时预览)
PREVIEW_NODE     = None
PREVIEW_NODE_ID  = None
PREVIEW_TARGETS  = []

WIDGETS = {}


# ════════════════════════════════════════════════════════════════
#  [辅助]
# ════════════════════════════════════════════════════════════════

def _log(msg, warn=False, dialog=False):
    """统一日志: print + 状态栏 + 可选警告 + 可选弹窗"""
    full = "{} {}".format(LOG_TAG, msg)
    print(full)
    # 写入 UI 下巴状态栏
    try:
        if 'status_bar' in WIDGETS and cmds.text(WIDGETS['status_bar'], exists=True):
            prefix = "⚠ " if warn else ""
            cmds.text(WIDGETS['status_bar'], edit=True, label=prefix + msg)
    except Exception:
        pass
    if warn:
        cmds.warning(full)
    if dialog:
        try:
            cmds.confirmDialog(
                title=WINDOW_TITLE, message=msg,
                button=["确定"], defaultButton="确定",
                icon="warning"
            )
        except Exception:
            pass


def _status_reset():
    """状态栏复位"""
    try:
        if 'status_bar' in WIDGETS and cmds.text(WIDGETS['status_bar'], exists=True):
            cmds.text(WIDGETS['status_bar'], edit=True, label="就绪")
    except Exception:
        pass


def _get_selected_meshes():
    """获取当前选中(含 hilite)中所有 mesh 的 transform 路径"""
    raw    = set(cmds.ls(selection=True, objectsOnly=True, long=True) or [])
    hilite = set(cmds.ls(hilite=True, long=True) or [])
    combined = list(raw.union(hilite))

    transforms = set()
    for obj in combined:
        if cmds.nodeType(obj) == 'transform':
            if cmds.listRelatives(obj, shapes=True, type='mesh', fullPath=True):
                transforms.add(obj)
        elif cmds.nodeType(obj) == 'mesh':
            parent = cmds.listRelatives(obj, parent=True, type='transform', fullPath=True)
            if parent:
                transforms.add(parent[0])
    return list(transforms)


def _resolve_selection():
    """解析当前选择, 区分'对象级'与'组件级'

    返回 (mode, targets):
      mode='component' → targets 为组件字符串列表 (如 pSphere1.e[3:8], .f[10])
      mode='object'    → targets 为 transform 长路径列表
      mode=None        → 选择为空或非 mesh
    """
    raw = cmds.ls(selection=True, long=True) or []
    if not raw:
        return None, []

    component_sel = [s for s in raw if '.' in s]
    object_sel    = [s for s in raw if '.' not in s]

    # 优先组件模式
    if component_sel:
        return 'component', component_sel

    # 对象模式
    transforms = []
    for obj in object_sel:
        if cmds.nodeType(obj) == 'transform':
            if cmds.listRelatives(obj, shapes=True, type='mesh', fullPath=True):
                if obj not in transforms:
                    transforms.append(obj)
        elif cmds.nodeType(obj) == 'mesh':
            par = cmds.listRelatives(obj, parent=True, type='transform', fullPath=True)
            if par and par[0] not in transforms:
                transforms.append(par[0])
    if transforms:
        return 'object', transforms
    return None, []


def _components_to_meshes(comps):
    """从组件列表反推所属 transform 长路径(去重保序)"""
    out = []
    for c in comps:
        base = c.split('.')[0]
        try:
            if cmds.nodeType(base) == 'transform':
                full = cmds.ls(base, long=True)
                if full and full[0] not in out:
                    out.append(full[0])
            elif cmds.nodeType(base) == 'mesh':
                par = cmds.listRelatives(base, parent=True, type='transform', fullPath=True)
                if par and par[0] not in out:
                    out.append(par[0])
        except Exception:
            pass
    return out


def _components_to_edges(comps):
    """把任意组件选择转换为边列表 (供 polySoftEdge 使用)"""
    try:
        edges = cmds.polyListComponentConversion(comps, toEdge=True, internal=False)
        edges = cmds.filterExpand(edges, selectionMask=32) or []
        return edges
    except Exception:
        return []


def _components_to_verts(comps):
    """把任意组件选择转换为顶点列表 (供 polyNormalPerVertex 使用)"""
    try:
        verts = cmds.polyListComponentConversion(comps, toVertex=True)
        verts = cmds.filterExpand(verts, selectionMask=31) or []
        return verts
    except Exception:
        return []


def _set_hard_edge_display(state):
    """开关视口的软硬边显示 - Maya 官方 polyOptions

    state=True : 软硬边区分显示 (软边细线, 硬边粗双线)
    state=False: 标准边显示 (所有边统一)
    """
    try:
        if state:
            cmds.polyOptions(gl=True, softEdge=True)
        else:
            cmds.polyOptions(gl=True, allEdges=True)
    except Exception as e:
        _log("软硬边显示切换失败: {}".format(e), warn=True, dialog=True)
        return False
    try:
        cmds.refresh(force=True)
    except Exception:
        pass
    return True


def _set_normal_display(state):
    """开关视口的法线显示 - 无选中时对所有 mesh 生效

    state=True 时记录原 normalSize 并设为 0.5;
    state=False 时只切 displayNormal, 不动 normalSize 避免覆盖用户值。
    """
    targets = _get_selected_meshes()
    if not targets:
        all_shapes = cmds.ls(type='mesh', long=True) or []
        targets = []
        for s in all_shapes:
            try:
                if cmds.getAttr(s + ".intermediateObject"):
                    continue
                par = cmds.listRelatives(s, parent=True, fullPath=True)
                if par:
                    targets.append(par[0])
            except Exception:
                pass
    if not targets:
        _log("场景内没有 mesh", warn=True, dialog=True)
        return False
    for m in targets:
        shapes = cmds.listRelatives(m, shapes=True, type='mesh', fullPath=True) or []
        for s in shapes:
            try:
                cmds.setAttr(s + ".displayNormal", 1 if state else 0)
            except Exception:
                pass
    try:
        cmds.refresh(force=True)
    except Exception:
        pass
    return True


# ════════════════════════════════════════════════════════════════
#  [区块1] 锁定 / 解锁法线
# ════════════════════════════════════════════════════════════════

def convert_normals_to_soft_hard(mesh_name, dot_threshold=DOT_THRESHOLD_DEFAULT):
    """单个 mesh: 读取当前锁定法线 → 解锁 → 全软 → 按法线断开还原硬边

    与 Maya FBX 导入 "Unlock Normals" 不同:
    FBX 选项只解锁 (丢失软硬边信息);
    本函数通过比较相邻面法线精确还原原始软硬边拓扑。
    """
    sel_list = om2.MSelectionList()
    sel_list.add(mesh_name)
    dag = sel_list.getDagPath(0)
    if dag.apiType() == om2.MFn.kTransform:
        dag.extendToShape()

    mesh_fn = om2.MFnMesh(dag)
    edge_iter = om2.MItMeshEdge(dag)

    hard_edges = []
    while not edge_iter.isDone():
        connected = edge_iter.getConnectedFaces()
        if len(connected) == 2:
            f1, f2 = connected[0], connected[1]
            v0 = edge_iter.vertexId(0)
            v1 = edge_iter.vertexId(1)
            try:
                # 检查两个顶点, 任一顶点法线不连续则判硬边
                n1_v0 = mesh_fn.getFaceVertexNormal(f1, v0, om2.MSpace.kWorld)
                n2_v0 = mesh_fn.getFaceVertexNormal(f2, v0, om2.MSpace.kWorld)
                n1_v1 = mesh_fn.getFaceVertexNormal(f1, v1, om2.MSpace.kWorld)
                n2_v1 = mesh_fn.getFaceVertexNormal(f2, v1, om2.MSpace.kWorld)
                if (n1_v0 * n2_v0) < dot_threshold or (n1_v1 * n2_v1) < dot_threshold:
                    hard_edges.append("{}.e[{}]".format(mesh_name, edge_iter.index()))
            except RuntimeError:
                pass
        edge_iter.next()

    cmds.polyNormalPerVertex(mesh_name, unFreezeNormal=True)
    cmds.polySoftEdge(mesh_name, angle=180, constructionHistory=False)
    if hard_edges:
        cmds.polySoftEdge(hard_edges, angle=0, constructionHistory=False)

    return len(hard_edges)


def _detect_hard_edges_in_set(edge_list, dot_threshold=DOT_THRESHOLD_DEFAULT):
    """在指定边集合内反推哪些边应该是硬边

    用于组件级"解锁法线": 仅判定用户所选的边, 不影响其他区域
    """
    if not edge_list:
        return []
    # 按 mesh 分组, 每个 mesh 建一次 MFnMesh
    by_mesh = {}
    for e in edge_list:
        if '.e[' not in e:
            continue
        mesh = e.split('.e[')[0]
        idx_str = e.split('.e[')[1].rstrip(']')
        # 支持 [3] 或 [3:7] 范围
        if ':' in idx_str:
            a, b = idx_str.split(':')
            indices = list(range(int(a), int(b) + 1))
        else:
            indices = [int(idx_str)]
        by_mesh.setdefault(mesh, set()).update(indices)

    hard = []
    for mesh, idx_set in by_mesh.items():
        try:
            sl = om2.MSelectionList()
            sl.add(mesh)
            dag = sl.getDagPath(0)
            if dag.apiType() == om2.MFn.kTransform:
                dag.extendToShape()
            mesh_fn = om2.MFnMesh(dag)
            it = om2.MItMeshEdge(dag)
            while not it.isDone():
                if it.index() in idx_set:
                    connected = it.getConnectedFaces()
                    if len(connected) == 2:
                        f1, f2 = connected[0], connected[1]
                        v0, v1 = it.vertexId(0), it.vertexId(1)
                        try:
                            n1_v0 = mesh_fn.getFaceVertexNormal(f1, v0, om2.MSpace.kWorld)
                            n2_v0 = mesh_fn.getFaceVertexNormal(f2, v0, om2.MSpace.kWorld)
                            n1_v1 = mesh_fn.getFaceVertexNormal(f1, v1, om2.MSpace.kWorld)
                            n2_v1 = mesh_fn.getFaceVertexNormal(f2, v1, om2.MSpace.kWorld)
                            if (n1_v0 * n2_v0) < dot_threshold or (n1_v1 * n2_v1) < dot_threshold:
                                hard.append("{}.e[{}]".format(mesh, it.index()))
                        except RuntimeError:
                            pass
                it.next()
        except Exception:
            pass
    return hard


def op_restore_soft_hard(*args):
    """解锁法线 (含软硬边反推) + 自动开启软硬边显示

    - 选了整个模型: 对整模解锁并反推全部软硬边
    - 选了组件 (边/面/顶点): 仅对该组件区域解锁; 软硬边反推仅作用于所选边集
    """
    mode, sel = _resolve_selection()
    if not mode:
        _log("请先选择模型或组件", warn=True, dialog=True)
        return

    cmds.undoInfo(openChunk=True, chunkName=UNDO_PREFIX + "Unlock")
    total_hard = 0
    fail_count = 0
    try:
        if mode == 'object':
            targets = sel
            for m in targets:
                try:
                    n = convert_normals_to_soft_hard(m)
                    total_hard += n
                except Exception as e:
                    fail_count += 1
                    _log("处理失败 {}: {}".format(m.split('|')[-1], e), warn=True)
            restore_sel = targets
            scope_desc = "{} 个模型".format(len(targets) - fail_count)
        else:
            # 组件模式: 解锁所选顶点 + 在所选边上做软硬边判定
            verts = _components_to_verts(sel)
            edges = _components_to_edges(sel)
            meshes = _components_to_meshes(sel)
            if verts:
                try:
                    cmds.polyNormalPerVertex(verts, unFreezeNormal=True)
                except Exception as e:
                    _log("局部解锁失败: {}".format(e), warn=True)
            # 在所选边集合内反推硬边
            try:
                hard_edges = _detect_hard_edges_in_set(edges) if edges else []
                if edges:
                    cmds.polySoftEdge(edges, angle=180, constructionHistory=False)
                if hard_edges:
                    cmds.polySoftEdge(hard_edges, angle=0, constructionHistory=False)
                total_hard = len(hard_edges)
            except Exception as e:
                fail_count += 1
                _log("局部反推失败: {}".format(e), warn=True)
            restore_sel = sel
            scope_desc = "组件区域 ({} 模型)".format(len(meshes))

        # 自动开启软硬边显示
        if _set_hard_edge_display(True):
            _sync_toggle_visual('toggle_hard_display', True)

        try:
            cmds.select(restore_sel, replace=True)
        except Exception:
            pass

        msg = "解锁完成: {} / {} 条硬边".format(scope_desc, total_hard)
        if fail_count:
            msg += " (失败 {})".format(fail_count)
        _log(msg)
    finally:
        cmds.undoInfo(closeChunk=True)


def op_lock_normals(*args):
    """锁定法线 (官方 Normals → Lock Normals); 支持对象级 / 组件级"""
    mode, sel = _resolve_selection()
    if not mode:
        _log("请先选择模型或组件", warn=True, dialog=True)
        return
    cmds.undoInfo(openChunk=True, chunkName=UNDO_PREFIX + "Lock")
    fail = 0
    try:
        if mode == 'object':
            for m in sel:
                try:
                    cmds.polyNormalPerVertex(m, freezeNormal=True)
                except Exception as e:
                    fail += 1
                    _log("锁定失败 {}: {}".format(m.split('|')[-1], e), warn=True)
            scope = "{} 个模型".format(len(sel) - fail)
        else:
            verts = _components_to_verts(sel)
            if verts:
                try:
                    cmds.polyNormalPerVertex(verts, freezeNormal=True)
                except Exception as e:
                    fail += 1
                    _log("局部锁定失败: {}".format(e), warn=True)
            scope = "组件区域 ({} 顶点)".format(len(verts))
        try:
            cmds.select(sel, replace=True)
        except Exception:
            pass
        msg = "已锁定法线: " + scope
        if fail:
            msg += " (失败 {})".format(fail)
        _log(msg)
    finally:
        cmds.undoInfo(closeChunk=True)


# ════════════════════════════════════════════════════════════════
#  [区块2] 二面角设置软硬边 + 实时预览
# ════════════════════════════════════════════════════════════════

def _is_preview_node_valid():
    global PREVIEW_NODE, PREVIEW_NODE_ID
    if not PREVIEW_NODE or not PREVIEW_NODE_ID:
        return False
    if not cmds.objExists(PREVIEW_NODE):
        PREVIEW_NODE = PREVIEW_NODE_ID = None
        return False
    cur_id = cmds.ls(PREVIEW_NODE, uuid=True)
    if not cur_id or cur_id[0] != PREVIEW_NODE_ID:
        PREVIEW_NODE = PREVIEW_NODE_ID = None
        return False
    return True


def _clear_preview_history():
    """只清理我们留下的 polySoftEdge 预览节点, 不动用户其他历史"""
    global PREVIEW_NODE, PREVIEW_NODE_ID
    try:
        transforms = cmds.ls(PREVIEW_TARGETS, objectsOnly=True) or []
        for t in transforms:
            stale = [n for n in (cmds.listHistory(t) or [])
                     if cmds.nodeType(n) == 'polySoftEdge']
            if stale:
                cmds.delete(stale)
    except Exception:
        pass
    PREVIEW_NODE = PREVIEW_NODE_ID = None


def _resolve_preview_targets(sel):
    """[兼容保留] 旧版回退用: 选中转为可预览的 mesh transform 列表"""
    return _components_to_meshes(sel) if sel else []


def _resolve_preview_scope():
    """解析当前选择, 返回二面角预览所需的 (mode, edges, meshes)

    - mode='component' : edges 为用户所选区域的边; meshes 为关联的 transform (用于历史清理)
    - mode='object'    : edges 为整个 mesh 的全部边; meshes 为 transform 列表
    - mode=None        : 无有效选择
    """
    mode, sel = _resolve_selection()
    if not mode:
        return None, [], []

    if mode == 'object':
        edges = cmds.filterExpand(
            cmds.polyListComponentConversion(sel, toEdge=True),
            selectionMask=32
        ) or []
        return 'object', edges, sel
    else:
        edges = _components_to_edges(sel)
        meshes = _components_to_meshes(sel)
        return 'component', edges, meshes


def preview_angle_softedge(*args):
    """拖滑块实时预览二面角软硬边 (支持组件级范围)"""
    global PREVIEW_NODE, PREVIEW_NODE_ID, PREVIEW_TARGETS

    val = cmds.intSliderGrp(WIDGETS['angle_slider'], q=True, value=True)
    mode, edges, meshes = _resolve_preview_scope()

    # 选择变了 → 清理旧预览, 切换到新作用域
    if meshes:
        if meshes != PREVIEW_TARGETS:
            if PREVIEW_TARGETS:
                _clear_preview_history()
            PREVIEW_TARGETS = meshes

    if not PREVIEW_TARGETS or not edges:
        return

    # 已有 history 节点 → 直接改 angle (瞬时刷新)
    if _is_preview_node_valid():
        try:
            cmds.setAttr(PREVIEW_NODE + ".angle", val)
            cmds.refresh()
            return
        except Exception:
            PREVIEW_NODE = PREVIEW_NODE_ID = None

    # 新建 history 节点
    try:
        verts = cmds.polyListComponentConversion(edges, toVertex=True)
        if verts:
            cmds.polyNormalPerVertex(verts, unFreezeNormal=True)
    except Exception:
        pass

    res = cmds.polySoftEdge(edges, angle=val, constructionHistory=True)
    if res:
        PREVIEW_NODE = res[0]
        uid = cmds.ls(PREVIEW_NODE, uuid=True)
        if uid:
            PREVIEW_NODE_ID = uid[0]

    cmds.refresh()


def apply_angle_softedge(*args):
    """确认应用: 烘焙预览 history → 选回原选择 (兼容对象级/组件级)"""
    global PREVIEW_NODE, PREVIEW_NODE_ID, PREVIEW_TARGETS
    targets = list(PREVIEW_TARGETS)
    val = cmds.intSliderGrp(WIDGETS['angle_slider'], q=True, value=True)

    cmds.undoInfo(openChunk=True, chunkName=UNDO_PREFIX + "Apply")
    try:
        if not targets:
            # 用户没拖过滑块 → 直接按当前选择执行 (支持对象/组件)
            mode, edges, meshes = _resolve_preview_scope()
            if not edges or not meshes:
                _log("请先选择模型或组件", warn=True, dialog=True)
                return
            try:
                verts = cmds.polyListComponentConversion(edges, toVertex=True)
                if verts:
                    cmds.polyNormalPerVertex(verts, unFreezeNormal=True)
                cmds.polySoftEdge(edges, angle=val, constructionHistory=False)
            except Exception as e:
                _log("应用失败: {}".format(e), warn=True)
            targets = meshes
        else:
            # 烘焙预览 history: 只删 polySoftEdge 节点, 不动其他历史
            for t in cmds.ls(targets, objectsOnly=True) or []:
                stale = [n for n in (cmds.listHistory(t) or [])
                         if cmds.nodeType(n) == 'polySoftEdge']
                if stale:
                    try:
                        cmds.delete(stale)  # delete = 烘焙
                    except Exception:
                        pass

        _log("二面角 {}° 已应用 ({} 个模型)".format(val, len(targets) if targets else 0))

        if targets:
            try:
                cmds.select(targets, replace=True)
            except Exception:
                pass
    except Exception as e:
        _log("应用失败: {}".format(e), warn=True, dialog=True)
    finally:
        PREVIEW_NODE = PREVIEW_NODE_ID = None
        PREVIEW_TARGETS = []
        cmds.undoInfo(closeChunk=True)


def cancel_angle_softedge(*args):
    """还原: 删除预览 history 恢复至预览前状态; 无预览时还原当前选中至全软"""
    global PREVIEW_NODE, PREVIEW_NODE_ID, PREVIEW_TARGETS
    targets = list(PREVIEW_TARGETS)

    # 没有预览态时, 退化为对当前选中执行 undo
    if not targets:
        sel = _get_selected_meshes()
        if not sel:
            _log("没有需要还原的预览", warn=True, dialog=True)
            return
        targets = sel

    cmds.undoInfo(openChunk=True, chunkName=UNDO_PREFIX + "Cancel")
    try:
        for t in cmds.ls(targets, objectsOnly=True) or []:
            hist = cmds.listHistory(t) or []
            nodes_to_delete = []
            for n in hist:
                ntype = cmds.nodeType(n)
                if ntype in ['mesh', 'transform', 'groupParts', 'groupId']:
                    continue
                if ntype in ['polySoftEdge', 'polyNormalPerVertex', 'polyNormal']:
                    nodes_to_delete.append(n)
                else:
                    break
            if nodes_to_delete:
                try:
                    cmds.delete(nodes_to_delete)
                except Exception:
                    pass
        _log("已还原至预览前状态")
    except Exception as e:
        _log("还原失败: {}".format(e), warn=True, dialog=True)
    finally:
        PREVIEW_NODE = PREVIEW_NODE_ID = None
        PREVIEW_TARGETS = []
        cmds.undoInfo(closeChunk=True)


# ════════════════════════════════════════════════════════════════
#  [区块3] 检查可视化 (开关式按钮)
# ════════════════════════════════════════════════════════════════

TOGGLE_STATE = {
    'normal_display': False,
    'hard_display':   False,
}


def _sync_toggle_visual(key, state):
    """同步按钮标签 (保持灰底, 仅文案切换)"""
    try:
        if key == 'toggle_normal_display':
            label = "隐藏法线" if state else "显示法线"
            cmds.button(WIDGETS[key], edit=True, label=label)
            TOGGLE_STATE['normal_display'] = state
        elif key == 'toggle_hard_display':
            label = "标准边显示" if state else "软硬边显示"
            cmds.button(WIDGETS[key], edit=True, label=label)
            TOGGLE_STATE['hard_display'] = state
    except Exception:
        pass


def toggle_normal_display(*args):
    new_state = not TOGGLE_STATE['normal_display']
    if _set_normal_display(new_state):
        _sync_toggle_visual('toggle_normal_display', new_state)
        _log("法线显示已{}".format("开启" if new_state else "关闭"))


def toggle_hard_display(*args):
    new_state = not TOGGLE_STATE['hard_display']
    if _set_hard_edge_display(new_state):
        _sync_toggle_visual('toggle_hard_display', new_state)
        _log("软硬边显示已{}".format("开启" if new_state else "关闭"))


def op_select_hard_edges(*args):
    """选中所有硬边 (使用 transform 路径, 兼容性更好)"""
    targets = _get_selected_meshes()
    if not targets:
        _log("请先选择模型", warn=True, dialog=True)
        return
    hard_all = []
    for m in targets:
        shapes = cmds.listRelatives(m, shapes=True, type='mesh', fullPath=True) or []
        if not shapes:
            continue
        try:
            sel = om2.MSelectionList()
            sel.add(shapes[0])
            dag = sel.getDagPath(0)
            it = om2.MItMeshEdge(dag)
            while not it.isDone():
                if not it.isSmooth:
                    # 用 transform 路径而非 shape, 视口选择更稳
                    hard_all.append("{}.e[{}]".format(m, it.index()))
                it.next()
        except Exception:
            pass
    if hard_all:
        cmds.select(hard_all, replace=True)
        cmds.selectMode(component=True)
        cmds.selectType(edge=True)
        _log("已选中 {} 条硬边".format(len(hard_all)))
    else:
        _log("当前模型未找到硬边", dialog=True)


# ════════════════════════════════════════════════════════════════
#  [UI]
# ════════════════════════════════════════════════════════════════

def on_ui_close():
    """UI 关闭时清理预览态"""
    global PREVIEW_TARGETS, WIDGETS
    if PREVIEW_TARGETS:
        try:
            _clear_preview_history()
        except Exception:
            pass
    PREVIEW_TARGETS = []
    WIDGETS = {}


def show_ui():
    if cmds.window(WINDOW_ID, exists=True):
        cmds.deleteUI(WINDOW_ID)
    dock_id = WINDOW_ID + "_Workspace"
    if cmds.workspaceControl(dock_id, exists=True):
        try:
            cmds.deleteUI(dock_id)
        except Exception:
            pass
    build_ui()


def build_ui():
    global WIDGETS
    WIDGETS = {}

    win = cmds.window(
        WINDOW_ID, title=WINDOW_TITLE,
        widthHeight=(W_WIN, 10),
        sizeable=False, resizeToFitChildren=True,
        minimizeButton=True, maximizeButton=False,
        toolbox=False
    )

    main = cmds.columnLayout(adjustableColumn=True, rowSpacing=2, columnOffset=('both', 6))
    cmds.scriptJob(uiDeleted=[main, on_ui_close], parent=main)

    cmds.separator(height=4, style='none')

    # ───────── 区块1: 锁定 / 解锁法线 ─────────
    cmds.frameLayout(
        label="1. 法线选项",
        collapsable=False, marginWidth=6, marginHeight=6,
        labelAlign='center'
    )
    cmds.rowLayout(
        numberOfColumns=2,
        columnWidth2=(148, 148),
        columnAttach=[(1, 'both', 1), (2, 'both', 1)]
    )
    cmds.button(
        label="锁定法线",
        height=BTN_H_PRIMARY,
        backgroundColor=COL_CANCEL,
        annotation="冻结当前法线 (Maya: Normals → Lock Normals)",
        command=op_lock_normals
    )
    cmds.button(
        label="解锁法线",
        height=BTN_H_PRIMARY,
        backgroundColor=COL_PRIMARY,
        annotation="解锁法线 + 按原法线反推软硬边 + 自动开启软硬边显示",
        command=op_restore_soft_hard
    )
    cmds.setParent('..')
    cmds.setParent('..')

    # ───────── 区块2: 二面角设置软硬边 ─────────
    cmds.frameLayout(
        label="2. 二面角软硬边 (实时预览)",
        collapsable=False, marginWidth=6, marginHeight=4,
        labelAlign='center'
    )
    cmds.rowLayout(
        numberOfColumns=3,
        columnWidth3=(196, 56, 56),
        adjustableColumn=1,
        columnAlign3=('left', 'right', 'right'),
        columnAttach=[(1, 'both', 0), (2, 'right', 2), (3, 'right', 0)]
    )
    WIDGETS['angle_slider'] = cmds.intSliderGrp(
        label="二面角", field=True,
        minValue=0, maxValue=180, value=30,
        columnWidth3=(44, 36, 106),
        columnAlign3=('right', 'center', 'left'),
        dragCommand=preview_angle_softedge,
        changeCommand=preview_angle_softedge
    )
    cmds.button(
        label="还原", width=54,
        height=BTN_H,
        backgroundColor=COL_CANCEL,
        annotation="删除预览 polySoftEdge 节点, 恢复至预览前状态",
        command=cancel_angle_softedge
    )
    cmds.button(
        label="应用", width=54,
        height=BTN_H,
        backgroundColor=COL_PRIMARY,
        annotation="烘焙预览结果, 固化当前二面角软硬边",
        command=apply_angle_softedge
    )
    cmds.setParent('..')
    cmds.setParent('..')

    # ───────── 区块3: 检查可视化 ─────────
    cmds.frameLayout(
        label="3. 检查可视化",
        collapsable=False, marginWidth=6, marginHeight=6,
        labelAlign='center'
    )
    cmds.rowLayout(
        numberOfColumns=3,
        columnWidth3=(98, 98, 98),
        columnAttach=[(1, 'both', 1), (2, 'both', 1), (3, 'both', 1)]
    )
    WIDGETS['toggle_normal_display'] = cmds.button(
        label="显示法线",
        height=BTN_H,
        backgroundColor=COL_TOGGLE,
        annotation="切换视口法线显示开关",
        command=toggle_normal_display
    )
    WIDGETS['toggle_hard_display'] = cmds.button(
        label="软硬边显示",
        height=BTN_H,
        backgroundColor=COL_TOGGLE,
        annotation="切换软硬边区分显示 (硬边粗双线)",
        command=toggle_hard_display
    )
    cmds.button(
        label="选择硬边线",
        height=BTN_H,
        annotation="选中所有硬边并切换到边组件模式",
        command=op_select_hard_edges
    )
    cmds.setParent('..')
    cmds.setParent('..')

    # ───────── 底部状态栏 (下巴) ─────────
    WIDGETS['status_bar'] = cmds.text(
        label="就绪",
        align='left',
        height=14,
        font='smallPlainLabelFont'
    )
    cmds.separator(height=4, style='none')

    cmds.showWindow(win)

    # 初始化开关状态
    _sync_toggle_visual('toggle_normal_display', False)
    _sync_toggle_visual('toggle_hard_display', False)
    _status_reset()


if __name__ == "__main__":
    show_ui()