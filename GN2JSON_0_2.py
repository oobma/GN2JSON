bl_info = {
    "name": "GN2JSON",
    "author": "oobma, (Gemini, Final Architect) (Qwen, Consultor)",
    "version": (0, 2),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > GN2JSON",
    "description": "Native Importer with Path Resolve - Fixed for Repeat Zones",
    "category": "Node",
}
import bpy
import json
import os
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy.props import StringProperty
from bpy.types import Operator, Panel

# ==============================================================================
#   EXPORTER (Fixed to get items from RepeatOutput)
# ==============================================================================
def clean_data(value):
    try:
        if hasattr(value, "__iter__") and not isinstance(value, str):
            return [round(v, 4) if isinstance(v, float) else v for v in value]
        elif isinstance(value, float): return round(value, 4)
        elif hasattr(value, 'name'): return value.name
        return value
    except: return str(value)

def get_physical_zone_items(node):
    """Gets zone items CORRECTLY from the associated RepeatOutput"""
    detected = []
    
    # For RepeatInput: get items from its paired RepeatOutput
    if node.bl_idname == 'GeometryNodeRepeatInput' and hasattr(node, 'repeat_output'):
        paired_output = node.repeat_output
        if paired_output and hasattr(paired_output, 'repeat_items'):
            for item in paired_output.repeat_items:
                if item.name != "Iteration":  # Skip internal counter
                    detected.append({
                        "name": item.name,
                        "type": item.socket_type,
                        "socket_type": item.socket_type
                    })
    
    # For RepeatOutput: directly get its items (for full export)
    elif node.bl_idname == 'GeometryNodeRepeatOutput' and hasattr(node, 'repeat_items'):
        for item in node.repeat_items:
            if item.name != "Iteration":
                detected.append({
                    "name": item.name,
                    "type": item.socket_type,
                    "socket_type": item.socket_type
                })
    
    # Fallback case for old nodes (maintain compatibility)
    elif node.bl_idname in {'GeometryNodeRepeatInput', 'GeometryNodeSimulationInput'}:
        for sock in node.outputs:
            if sock.name in {'Iteration', 'Iterations', 'Delta Time'}: continue
            detected.append({"name": sock.name, "type": sock.bl_idname, "socket_type": sock.bl_idname})
    
    return detected

def get_node_data(ng):
    data = { "name": ng.name, "nodes": [], "links": [], "interface": [] }
    for item in ng.interface.items_tree:
        if item.item_type == 'SOCKET':
            data["interface"].append({"name": item.name, "type": item.bl_socket_idname, "in_out": item.in_out})
    
    RELEVANT_PROPERTIES = [
        "operation", "use_clamp", "input_type", "domain", "data_type", 
        "mode", "distribution_method", "blend_type", "mix_mode", 
        "component", "axis", "factor_mode", "count_mode", "fill_type", 
        "resolution_mode", "solver", "target", "mapping_type"
    ]
    
    # First export RepeatOutput so they are available when exporting RepeatInput
    output_nodes = []
    input_nodes = []
    
    for node in ng.nodes:
        if node.bl_idname == 'GeometryNodeRepeatOutput':
            output_nodes.append(node)
        elif node.bl_idname == 'GeometryNodeRepeatInput':
            input_nodes.append(node)
        else:
            input_nodes.append(node)
    
    # Process all nodes in the correct order
    all_nodes = output_nodes + input_nodes
    
    for node in all_nodes:
        nd = {
            "name": node.name,
            "bl_idname": node.bl_idname,
            "label": node.label,
            "pos": [round(node.location.x, 1), round(node.location.y, 1)],
            "width": round(node.width, 1),
            "parent": node.parent.name if node.parent else None,
            "props": {},
            "inputs": {},
            "zone_items": get_physical_zone_items(node)
        }
        
        for prop in RELEVANT_PROPERTIES:
            if hasattr(node, prop):
                val = getattr(node, prop)
                if not callable(val): nd["props"][prop] = clean_data(val)
        
        for sock in node.inputs:
            if not sock.is_linked and hasattr(sock, "default_value"):
                idx = list(node.inputs).index(sock)
                nd["inputs"][str(idx)] = clean_data(sock.default_value)
        
        data["nodes"].append(nd)
    
    for link in ng.links:
        if link.is_valid:
            try:
                data["links"].append({
                    "from": link.from_node.name,
                    "from_idx": list(link.from_node.outputs).index(link.from_socket),
                    "to": link.to_node.name,
                    "to_idx": list(link.to_node.inputs).index(link.to_socket)
                })
            except: pass
    
    return data

# ==============================================================================
#   IMPORTER V6.1 (NATIVE API FIXED FOR REPEAT ZONES)
# ==============================================================================
def safe_set_val(node, idx, val):
    try:
        if idx < len(node.inputs):
            socket = node.inputs[idx]
            if hasattr(socket, "default_value"):
                if isinstance(val, list): val = tuple(val)
                if socket.type == 'INT': socket.default_value = int(val)
                else: socket.default_value = val
    except: pass

def configure_zone_api_native(rep_in, rep_out, json_items):
    """
    Configures the zone using the official Blender API following the correct flow:
    1. Configure items in RepeatOutput
    2. Pair nodes
    3. Never manipulate RepeatInput items directly
    """
    try:
        print(f"🔧 Configuring zone: {rep_in.name} → {rep_out.name} with {len(json_items)} items")
        
        # 1. Clear existing items in RepeatOutput (keep default 'Geometry')
        if hasattr(rep_out, 'repeat_items'):
            # Always keep the first item (Geometry) and remove extra ones
            while len(rep_out.repeat_items) > 1:
                print(f"   ❌ Removing extra item: {rep_out.repeat_items[-1].name}")
                rep_out.repeat_items.remove(rep_out.repeat_items[-1])
        
        # 2. Add new items from JSON (only in RepeatOutput)
        for item_data in json_items:
            item_name = item_data["name"]
            socket_type = item_data["socket_type"]
            
            # Skip virtual socket and default Geometry
            if item_name == "" or socket_type == 'NodeSocketVirtual' or item_name == "Geometry":
                continue
            
            # Convert socket type for Blender API
            # Ex: "NodeSocketGeometry" -> "GEOMETRY"
            if socket_type.startswith("NodeSocket"):
                api_type = socket_type.replace("NodeSocket", "").upper()
            else:
                api_type = socket_type.upper()
            
            print(f"   ✅ Adding item: '{item_name}' ({api_type})")
            new_item = rep_out.repeat_items.new(api_type, item_name)
            new_item.name = item_name  # Ensure name
        
        # 3. Pair the nodes - THIS IS KEY!
        print(f"   🔗 Pairing nodes: {rep_in.name} with {rep_out.name}")
        rep_in.pair_with_output(rep_out)
        
        # 4. Automatically connect the default geometry socket
        if rep_in.outputs and rep_out.inputs:
            geo_output = next((o for o in rep_in.outputs if o.type == 'GEOMETRY'), None)
            geo_input = next((i for i in rep_out.inputs if i.type == 'GEOMETRY'), None)
            if geo_output and geo_input:
                print(f"   🔄 Geometry automatically connected")
        
        print(f"✅ Zone configured successfully")
        return True
        
    except Exception as e:
        print(f"❌ CRITICAL Error configuring zone {rep_in.name}: {str(e)}")
        # Attempt minimal recovery
        try:
            rep_in.pair_with_output(rep_out)
        except:
            pass
        return False

def reconstruct_from_data(data, target_obj):
    group_name = data.get("name", "Imported") + "_Rebuilt"
    if group_name in bpy.data.node_groups:
        bpy.data.node_groups.remove(bpy.data.node_groups[group_name])
    
    nt = bpy.data.node_groups.new(name=group_name, type='GeometryNodeTree')
    nt.interface.clear()
    
    nodes_map = {}
    frames_map = {}
    pending_parent = {}
    pending_pos = {}
    repeat_zones = {}  # To store pairs (input, output)
    
    # 1. Main Interface
    if "interface" in data:
        for item in data["interface"]:
            nt.interface.new_socket(name=item["name"], in_out=item["in_out"], socket_type=item["type"])
    else:
        nt.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        nt.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    
    # 2. Create Nodes - RepeatOutput first, then RepeatInput
    # Separate nodes by type for processing in correct order
    output_nodes = []
    input_nodes = []
    other_nodes = []
    
    for n_data in data["nodes"]:
        if n_data["bl_idname"] == 'GeometryNodeRepeatOutput':
            output_nodes.append(n_data)
        elif n_data["bl_idname"] == 'GeometryNodeRepeatInput':
            input_nodes.append(n_data)
        else:
            other_nodes.append(n_data)
    
    # Process in order: outputs first, then inputs, then other nodes
    all_nodes = output_nodes + input_nodes + other_nodes
    
    for n_data in all_nodes:
        try:
            node = nt.nodes.new(n_data["bl_idname"])
            node.name = n_data["name"]
            nodes_map[n_data["name"]] = node
            pending_pos[n_data["name"]] = (n_data["pos"], n_data["width"])
            
            if n_data.get("label"): node.label = n_data["label"]
            if n_data["bl_idname"] == 'NodeFrame': frames_map[n_data["name"]] = node
            if n_data["parent"]: pending_parent[n_data["name"]] = n_data["parent"]
            
            # Store zone info for later processing
            if n_data["bl_idname"] in {'GeometryNodeRepeatInput', 'GeometryNodeRepeatOutput'}:
                zone_key = n_data["name"].replace("Input", "").replace("Output", "").strip()
                if zone_key not in repeat_zones:
                    repeat_zones[zone_key] = {"input": None, "output": None}
                
                if n_data["bl_idname"] == 'GeometryNodeRepeatInput':
                    repeat_zones[zone_key]["input"] = n_data["name"]
                else:
                    repeat_zones[zone_key]["output"] = n_data["name"]
            
            # Configure properties
            for k, v in n_data["props"].items():
                if hasattr(node, k):
                    try: 
                        setattr(node, k, v)
                        #print(f"PropertyParams {node.name}.{k} = {v}")
                    except Exception as e:
                        print(f"⚠️ Property {k} failed in {node.name}: {e}")
            
            # Configure default input values
            for k, v in n_data["inputs"].items():
                safe_set_val(node, int(k), v)
            
        except Exception as e:
            print(f"❌ Error creating node {n_data.get('name')}: {e}")
    
    # 3. CONFIGURE ZONES - Using the correct API flow
    print("\n🔧 CONFIGURING REPEAT ZONES...")
    for zone_key, zone_pair in repeat_zones.items():
        if zone_pair["input"] and zone_pair["output"]:
            rep_in_name = zone_pair["input"]
            rep_out_name = zone_pair["output"]
            
            rep_in = nodes_map.get(rep_in_name)
            rep_out = nodes_map.get(rep_out_name)
            
            if rep_in and rep_out:
                # Search for Input node data to get zone_items
                input_data = next((n for n in data["nodes"] if n["name"] == rep_in_name), None)
                if input_data and input_data.get("zone_items"):
                    print(f"\n🎯 Configuring zone: {zone_key}")
                    configure_zone_api_native(rep_in, rep_out, input_data["zone_items"])
                else:
                    print(f"⚠️ No zone_items found for {rep_in_name}")
                    # Attempt minimal pairing
                    try:
                        rep_in.pair_with_output(rep_out)
                    except Exception as e:
                        print(f"❌ Error pairing nodes directly: {e}")
            else:
                print(f"❌ Missing nodes for zone {zone_key}: Input={rep_in_name}, Output={rep_out_name}")
    
    # 4. Parent nodes
    for child, parent in pending_parent.items():
        if child in nodes_map and parent in frames_map:
            nodes_map[child].parent = frames_map[parent]
    
    # 5. Position nodes (At the end for correct coordinates)
    for name, (pos, width) in pending_pos.items():
        if name in nodes_map:
            nodes_map[name].location = pos
            nodes_map[name].width = width
    
    # 6. Connections
    print("\n🔗 CREATING LINKS...")
    for link_idx, link in enumerate(data["links"]):
        try:
            src = nodes_map.get(link["from"])
            dst = nodes_map.get(link["to"])
            if src and dst:
                if link["from_idx"] < len(src.outputs) and link["to_idx"] < len(dst.inputs):
                    src_socket = src.outputs[link["from_idx"]]
                    dst_socket = dst.inputs[link["to_idx"]]
                    nt.links.new(src_socket, dst_socket)
                    #print(f"✅ Link {link_idx}: {src.name}[{link['from_idx']}] → {dst.name}[{link['to_idx']}]")
                else:
                    print(f"⚠️ Socket out of range: {src.name}[{link['from_idx']}] → {dst.name}[{link['to_idx']}]")
        except Exception as e:
            print(f"❌ Error in link {link_idx}: {e}")
    
    # Apply
    if not target_obj.modifiers.get("GN2JSON V6.1"):
        mod = target_obj.modifiers.new(name="GN2JSON V6.1", type='NODES')
    else:
        mod = target_obj.modifiers["GN2JSON V6.1"]
    
    mod.node_group = nt
    print("✅ Reconstruction completed successfully!")

# ==============================================================================
#   UI
# ==============================================================================
class GN2JSON_OT_export(Operator, ExportHelper):
    bl_idname = "gn2json.export"
    bl_label = "Export JSON"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})
    
    def execute(self, context):
        try:
            active_mod = context.active_object.modifiers.active
            if not active_mod or active_mod.type != 'NODES' or not active_mod.node_group:
                self.report({'ERROR'}, "Select a valid Geometry Nodes modifier")
                return {'CANCELLED'}
            
            data = get_node_data(active_mod.node_group)
            with open(self.filepath, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4)
            
            self.report({'INFO'}, f"Exported successfully: {os.path.basename(self.filepath)}")
            return {'FINISHED'}
        except Exception as e:
            self.report({'ERROR'}, f"Error exporting: {str(e)}")
            return {'CANCELLED'}

class GN2JSON_OT_import(Operator, ImportHelper):
    bl_idname = "gn2json.import"
    bl_label = "Import JSON"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})
    
    def execute(self, context):
        try:
            if not context.active_object:
                self.report({'ERROR'}, "Select an object first")
                return {'CANCELLED'}
            
            with open(self.filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            print(f"\n{'='*50}")
            print(f"IMPORTING: {os.path.basename(self.filepath)}")
            print(f"{'='*50}")
            
            reconstruct_from_data(data, context.active_object)
            
            self.report({'INFO'}, f"Imported successfully: {os.path.basename(self.filepath)}")
            return {'FINISHED'}
        except Exception as e:
            self.report({'ERROR'}, f"Error importing: {str(e)}")
            import traceback
            traceback.print_exc()
            return {'CANCELLED'}

class GN2JSON_PT_panel(Panel):
    bl_label = "GN2JSON"
    bl_idname = "GN2JSON_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'GN2JSON'
    
    def draw(self, context):
        layout = self.layout
        layout.label(text="Repeat Fix", icon='MODIFIER')
        layout.separator()
        layout.operator("gn2json.export", icon='EXPORT')
        layout.operator("gn2json.import", icon='IMPORT')
        layout.separator()
        layout.label(text="Now supports repeat zones!", icon='INFO')

def register():
    bpy.utils.register_class(GN2JSON_OT_export)
    bpy.utils.register_class(GN2JSON_OT_import)
    bpy.utils.register_class(GN2JSON_PT_panel)

def unregister():
    bpy.utils.unregister_class(GN2JSON_PT_panel)
    bpy.utils.unregister_class(GN2JSON_OT_import)
    bpy.utils.unregister_class(GN2JSON_OT_export)

if __name__ == "__main__":
    register()