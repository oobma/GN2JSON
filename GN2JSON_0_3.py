bl_info = {
    "name": "GN2JSON",
    "author": "oobma & Gemini (Final Architect)",
    "version": (0, 3),
    "blender": (4, 1, 0),
    "location": "View3D > Sidebar > GN2JSON",
    "description": "Export/Import Geometry Nodes modifiers to JSON format",
    "category": "Node",
}

import bpy
import json
import mathutils
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy.props import StringProperty
from bpy.types import Operator, Panel

# ==============================================================================
#   ZONE CONFIGURATION
# ==============================================================================
ZONE_CONFIG = {
    'GeometryNodeRepeatInput': { 'role': 'Input', 'partner_type': 'Repeat', 'coll_prop': None },
    'GeometryNodeRepeatOutput': { 'role': 'Output', 'partner_type': 'Repeat', 'coll_prop': 'repeat_items' },
    'GeometryNodeSimulationInput': { 'role': 'Input', 'partner_type': 'Sim', 'coll_prop': None },
    'GeometryNodeSimulationOutput': { 'role': 'Output', 'partner_type': 'Sim', 'coll_prop': 'simulation_items' },
    'GeometryNodeForeachGeometryElementInput': { 'role': 'Input', 'partner_type': 'Foreach', 'coll_prop': None },
    'GeometryNodeForeachGeometryElementOutput': { 'role': 'Output', 'partner_type': 'Foreach', 'coll_prop': 'input_items' }
}
ALL_ZONE_IDS = set(ZONE_CONFIG.keys())

# ==============================================================================
#   UTILS
# ==============================================================================
def clean_data(value):
    try:
        if isinstance(value, mathutils.Vector): return [round(v, 6) for v in value]
        elif isinstance(value, mathutils.Euler): return [round(v, 6) for v in value]
        elif isinstance(value, mathutils.Color): return [round(v, 6) for v in value]
        elif isinstance(value, (bpy.types.Object, bpy.types.Collection, bpy.types.Material, bpy.types.Image, bpy.types.Texture)): return value.name
        elif hasattr(value, "__iter__") and not isinstance(value, str): return [round(v, 6) if isinstance(v, float) else v for v in value]
        elif isinstance(value, float): return round(value, 6)
        return value
    except: return str(value)

def get_node_dynamic_props(node):
    props = {}
    IGNORE = {
        'rna_type', 'name', 'type', 'location', 'width', 'height', 'dimensions',
        'select', 'parent', 'inputs', 'outputs', 'internal_links', 'bl_idname',
        'label', 'hide', 'width_hidden', 'color', 'use_custom_color', 'mute',
        'is_active_output', 'is_valid', 'active_index', 'zone_id', 'pairing'
    }
    for prop_id in node.bl_rna.properties.keys():
        if prop_id in IGNORE: continue
        prop_def = node.bl_rna.properties[prop_id]
        if prop_def.is_readonly: continue
        try:
            val = getattr(node, prop_id)
            if prop_def.type in {'POINTER', 'COLLECTION'}: continue 
            props[prop_id] = clean_data(val)
        except: pass
    return props

def get_modifier_inputs_by_name(mod):
    if not mod or not mod.node_group: return {}
    settings = {}
    for item in mod.node_group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT':
            try:
                raw_val = mod.get(item.identifier)
                if raw_val is not None: settings[item.name] = clean_data(raw_val)
            except: pass
    return settings

def get_interface_layout(ng):
    layout = []
    if not ng.interface: return layout
    for item in ng.interface.items_tree:
        entry = { 
            "name": item.name, 
            "item_type": item.item_type, 
            "parent_name": item.parent.name if item.parent else None 
        }
        if item.item_type == 'PANEL':
            entry["description"] = item.description
            entry["default_closed"] = item.default_closed
        elif item.item_type == 'SOCKET':
            entry["type"] = item.bl_socket_idname
            entry["in_out"] = item.in_out
            if hasattr(item, "description"): entry["description"] = item.description
            if hasattr(item, "min_value"): entry["min_value"] = clean_data(item.min_value)
            if hasattr(item, "max_value"): entry["max_value"] = clean_data(item.max_value)
            if hasattr(item, "default_value"): entry["default_value"] = clean_data(item.default_value)
            if hasattr(item, "attribute_domain"): entry["attribute_domain"] = item.attribute_domain
        layout.append(entry)
    return layout

def get_node_data(ng):
    # Save 'is_modifier' status to ensure rebuilt groups act as modifiers
    data = { 
        "name": ng.name, 
        "is_modifier": getattr(ng, "is_modifier", True),
        "nodes": [], "links": [], "interface": get_interface_layout(ng) 
    }
    
    for node in ng.nodes:
        z_items = []
        config = ZONE_CONFIG.get(node.bl_idname)
        target = node; coll_prop = config.get('coll_prop') if config else None
        if config and config['role'] == 'Input':
            target = getattr(node, 'repeat_output', getattr(node, 'paired_output', None))
            if target: coll_prop = ZONE_CONFIG.get(target.bl_idname, {}).get('coll_prop')
        if target and coll_prop and hasattr(target, coll_prop):
            collection = getattr(target, coll_prop)
            z_items = [{"name": i.name, "socket_type": i.socket_type} for i in collection if i.name not in {"Iteration", "Geometry"}]

        nd = {
            "name": node.name, "bl_idname": node.bl_idname, "label": node.label,
            "pos": [round(node.location.x, 1), round(node.location.y, 1)], "width": round(node.width, 1),
            "parent": node.parent.name if node.parent else None,
            "hide": node.hide, "mute": node.mute,
            "use_custom_color": node.use_custom_color, "color": [node.color.r, node.color.g, node.color.b],
            "props": get_node_dynamic_props(node), "inputs": {}, "zone_items": z_items, 
            "enum_items": [{"name": i.name} for i in getattr(node, 'enum_items', [])],
        }
        if node.bl_idname == 'GeometryNodeGroup' and node.node_tree: nd["props"]["node_tree_name"] = node.node_tree.name
        for idx, sock in enumerate(node.inputs):
            if not sock.is_linked and hasattr(sock, "default_value"): nd["inputs"][str(idx)] = clean_data(sock.default_value)
        data["nodes"].append(nd)
    
    for link in ng.links:
        if link.is_valid:
            try: data["links"].append({"from": link.from_node.name, "from_idx": list(link.from_node.outputs).index(link.from_socket), "to": link.to_node.name, "to_idx": list(link.to_node.inputs).index(link.to_socket)})
            except: pass
    return data

# ==============================================================================
#   RECONSTRUCTION 
# ==============================================================================
def run_add_zone_operator(nt, input_type, output_type):
    win = bpy.context.window
    area = next((a for a in bpy.context.screen.areas if a.type == 'NODE_EDITOR'), None)
    if not area:
        for w in bpy.context.window_manager.windows:
            for s in w.screen.areas:
                if s.type == 'NODE_EDITOR': area = s; win = w; break
    if area:
        orig = area.spaces[0].node_tree; area.spaces[0].node_tree = nt
        try:
            with bpy.context.temp_override(window=win, area=area, region=area.regions[-1]):
                res = bpy.ops.node.add_zone(use_transform=False, input_node_type=input_type, output_node_type=output_type, add_default_geometry_link=('Foreach' in input_type))
                if 'FINISHED' in res:
                    sel = [n for n in nt.nodes if n.select]
                    if len(sel) == 2: return sel
        except: area.spaces[0].node_tree = orig
    return None

def safe_set_val(node, idx, val):
    try:
        if idx < len(node.inputs):
            s = node.inputs[idx]
            if hasattr(s, "default_value"):
                if s.type == 'VECTOR' and isinstance(val, list): s.default_value = mathutils.Vector(tuple(val))
                elif s.type == 'ROTATION' and isinstance(val, list): s.default_value = mathutils.Euler(tuple(val))
                elif s.type == 'RGBA' and isinstance(val, list): s.default_value = val
                elif s.type == 'INT': s.default_value = int(val)
                else: s.default_value = tuple(val) if isinstance(val, list) else val
    except: pass

def rebuild_interface(nt, interface_data):
    nt.interface.clear()
    
    panel_map = {}
    # Pass 1: Panels (Stability)
    for item in interface_data:
        if item["item_type"] == 'PANEL':
            try:
                obj = nt.interface.new_panel(item["name"])
                if "description" in item: obj.description = item.get("description", "")
                if "default_closed" in item: obj.default_closed = item["default_closed"]
                panel_map[item["name"]] = obj
            except: pass

    # Pass 2: Sockets with Live Parent Reference
    for item in interface_data:
        if item["item_type"] == 'SOCKET':
            p_name = item.get("parent_name")
            parent_ref = panel_map.get(p_name) if p_name else None
                
            try:
                obj = nt.interface.new_socket(item["name"], in_out=item["in_out"], socket_type=item["type"], parent=parent_ref)
                if "description" in item: obj.description = item.get("description", "")
                
                def set_attr(attr, val):
                    if hasattr(obj, attr):
                        cur = type(getattr(obj, attr))
                        if "Vector" in str(cur) and isinstance(val, list): setattr(obj, attr, mathutils.Vector(tuple(val)))
                        elif "Color" in str(cur) and isinstance(val, list): setattr(obj, attr, val)
                        else: setattr(obj, attr, val)

                if "min_value" in item: set_attr("min_value", item["min_value"])
                if "max_value" in item: set_attr("max_value", item["max_value"])
                if item["type"] != "NodeSocketMenu":
                    if "default_value" in item: set_attr("default_value", item["default_value"])
                if "attribute_domain" in item: obj.attribute_domain = item["attribute_domain"]
            except Exception as e:
                print(f"GN2JSON: Error {item['name']}: {e}")

def restore_modifier_inputs_by_name(mod, settings):
    if not mod.node_group or not settings: return
    name_to_ident = {}
    # Only map SOCKETS
    for item in mod.node_group.interface.items_tree:
        if item.item_type == 'SOCKET' and item.in_out == 'INPUT': name_to_ident[item.name] = item.identifier
    
    for name, raw_val in settings.items():
        if name in name_to_ident:
            ident = name_to_ident[name]
            socket_def = next((x for x in mod.node_group.interface.items_tree if x.item_type == 'SOCKET' and x.identifier == ident), None)
            if socket_def:
                try:
                    final_val = raw_val
                    st = socket_def.socket_type
                    if st == 'NodeSocketMenu': final_val = int(raw_val) if raw_val is not None else 0
                    elif st == 'NodeSocketObject': final_val = bpy.data.objects.get(raw_val)
                    elif st == 'NodeSocketMaterial': final_val = bpy.data.materials.get(raw_val)
                    elif st == 'NodeSocketCollection': final_val = bpy.data.collections.get(raw_val)
                    elif st == 'NodeSocketImage': final_val = bpy.data.images.get(raw_val)
                    elif st == 'NodeSocketTexture': final_val = bpy.data.textures.get(raw_val)
                    elif st == 'NodeSocketVector' and isinstance(raw_val, list): final_val = mathutils.Vector(tuple(raw_val))
                    
                    if final_val is not None: mod[ident] = final_val
                except: pass

def reconstruct_from_data(data, target_obj):
    tree_base = data.get("name", "GeoNodes")
    # Try to preserve name without 'Rebuilt' if possible to help UI fidelity, append only if exists and used elsewhere
    final_name = tree_base
    if final_name in bpy.data.node_groups: final_name += "_Rebuilt"
        
    if final_name in bpy.data.node_groups: bpy.data.node_groups.remove(bpy.data.node_groups[final_name])
    nt = bpy.data.node_groups.new(name=final_name, type='GeometryNodeTree')
    if "is_modifier" in data: nt.is_modifier = data["is_modifier"] # Make sure it acts as tool/mod correctly
    nt.interface.clear()
    
    if "interface" in data: rebuild_interface(nt, data["interface"])

    node_map = {}
    node_list = data["nodes"]
    zones_done = set()
    pairs = {}
    
    for n in node_list:
        if n["bl_idname"] in ALL_ZONE_IDS:
            base = n["name"].replace(" Input", "").replace(" Output", "").strip()
            role = "input" if "Input" in n["bl_idname"] else "output"
            if base not in pairs: pairs[base] = {}
            pairs[base][role] = n

    for pair in pairs.values():
        if "input" in pair and "output" in pair:
            inp, outp = pair["input"], pair["output"]
            for x in nt.nodes: x.select = False
            new = run_add_zone_operator(nt, inp["bl_idname"], outp["bl_idname"])
            if new:
                for nd in new:
                    name = inp["name"] if 'Input' in nd.bl_idname else outp["name"]
                    nd.name = name; node_map[name] = nd
                zones_done.add(inp["name"]); zones_done.add(outp["name"])

    for n_data in node_list:
        name = n_data["name"]
        if name in zones_done: node = node_map[name]
        else:
            try: node = nt.nodes.new(n_data["bl_idname"]); node.name = name; node_map[name] = node
            except: continue
        
        node.location = n_data["pos"]; node.width = n_data["width"]
        if n_data.get("label"): node.label = n_data["label"] 
        if "hide" in n_data: node.hide = n_data["hide"]
        if "mute" in n_data: node.mute = n_data["mute"]
        if "use_custom_color" in n_data and n_data["use_custom_color"]:
            node.use_custom_color = True; node.color = mathutils.Color(tuple(n_data["color"]))
            
        props = n_data.get("props", {})
        if node.bl_idname == 'GeometryNodeGroup':
            t = props.get("node_tree_name"); 
            if t and t in bpy.data.node_groups: node.node_tree = bpy.data.node_groups[t]
        
        if "enum_items" in n_data and node.bl_idname == 'GeometryNodeMenuSwitch':
             node.data_type = props.get("data_type", "FLOAT"); node.enum_items.clear()
             for i in n_data["enum_items"]: node.enum_items.new(i["name"]).name = i["name"]

        for k, v in props.items():
            if k in {'node_tree_name', 'zone_id', 'pairing'}: continue
            if hasattr(node, k):
                try: setattr(node, k, v)
                except:
                     try: setattr(node, k, mathutils.Vector(tuple(v)) if isinstance(getattr(node,k), mathutils.Vector) else v)
                     except: pass
        
        if 'Output' in node.bl_idname:
            items = n_data.get("zone_items", [])
            conf = ZONE_CONFIG.get(node.bl_idname)
            if items and conf:
                prop = conf['coll_prop']
                if hasattr(node, prop):
                    coll = getattr(node, prop); cur = {i.name for i in coll}
                    for itm in items:
                        if itm["name"] not in cur and itm["name"] not in {"Geometry","Iteration"}:
                            typ = itm["socket_type"].replace("NodeSocket","").upper()
                            if "COLOR" in typ: typ = "RGBA"
                            try: coll.new(typ, itm["name"])
                            except: pass

    for l in data.get("links", []):
        try: nt.links.new(node_map[l["from"]].outputs[l["from_idx"]], node_map[l["to"]].inputs[l["to_idx"]])
        except: pass

    frames = {n['name']: node_map[n['name']] for n in node_list if n['bl_idname'] == 'NodeFrame'}
    for n in node_list:
        if n['name'] in node_map:
            nd = node_map[n['name']]
            for k, v in n.get("inputs", {}).items(): safe_set_val(nd, int(k), v)
            if n.get("parent") in frames: nd.parent = frames[n.get("parent")]

    # --- Final Modifier Sync (The Visual "One Level" Fix) ---
    # Reuse or Create modifier
    mod_name = nt.name # Keep modifier name identical to data name for visual cleanliness
    
    if target_obj.modifiers.get(mod_name):
        mod = target_obj.modifiers[mod_name]
    else:
        mod = target_obj.modifiers.new(name=mod_name, type='NODES')
    
    mod.node_group = nt
    mod.show_expanded = True # Ensure header is open like original
    
    restore_modifier_inputs_by_name(mod, data.get("modifier_settings", {}))
    return nt

class GN2JSON_OT_export(Operator, ExportHelper):
    bl_idname = "gn2json.export"; bl_label = "Export JSON"; filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})
    def execute(self, context):
        mod = context.active_object.modifiers.active
        if not mod or mod.type != 'NODES': return {'CANCELLED'}
        data = get_node_data(mod.node_group)
        data["modifier_settings"] = get_modifier_inputs_by_name(mod)
        with open(self.filepath, 'w') as f: json.dump(data, f, indent=2)
        return {'FINISHED'}

class GN2JSON_OT_import(Operator, ImportHelper):
    bl_idname = "gn2json.import"; bl_label = "Import JSON"; filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})
    def execute(self, context):
        if not context.active_object: return {'CANCELLED'}
        try:
            with open(self.filepath, 'r') as f: data = json.load(f)
            reconstruct_from_data(data, context.active_object)
            return {'FINISHED'}
        except Exception as e: self.report({'ERROR'}, f"Fail: {e}"); return {'CANCELLED'}

class GN2JSON_PT_panel(Panel):
    bl_label = "GN2JSON v2.9"; bl_idname = "GN2JSON_PT_panel"; bl_space_type = 'VIEW_3D'; bl_region_type = 'UI'; bl_category = 'GN2JSON'
    def draw(self, context): self.layout.operator("gn2json.export", icon='EXPORT'); self.layout.operator("gn2json.import", icon='IMPORT')

def register(): bpy.utils.register_class(GN2JSON_OT_export); bpy.utils.register_class(GN2JSON_OT_import); bpy.utils.register_class(GN2JSON_PT_panel)
def unregister(): bpy.utils.unregister_class(GN2JSON_PT_panel); bpy.utils.unregister_class(GN2JSON_OT_import); bpy.utils.unregister_class(GN2JSON_OT_export)
if __name__ == "__main__": register()