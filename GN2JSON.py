bl_info = {
    "name": "GN2JSON",
    "author": "oobma, (Gemini, Final Architect)",
    "version": (0, 1),
    "blender": (4, 0, 0),
    "location": "View3D > Sidebar > GN2JSON",
    "description": "Exportar e Importar Geometry Nodes (Fix Posiciones y Zonas)",
    "category": "Node",
}

import bpy
import json
import os
import ast
from bpy_extras.io_utils import ExportHelper, ImportHelper
from bpy.props import StringProperty, BoolProperty
from bpy.types import Operator, Panel

# ==============================================================================
#   LÓGICA DE EXTRACCIÓN (EXPORT)
# ==============================================================================

def clean_data(value):
    """Limpia datos de Blender para JSON"""
    try:
        if hasattr(value, "__iter__") and not isinstance(value, str):
            return [round(v, 4) if isinstance(v, float) else v for v in value]
        elif isinstance(value, float):
            return round(value, 4)
        elif hasattr(value, 'name'):
            return value.name
        return value
    except: return str(value)

def inspect_zone_sockets(node):
    """Extrae sockets dinámicos inspeccionando las salidas físicas (V21 Strategy)"""
    detected = []
    # Solo miramos nodos de zona conocidos
    if node.bl_idname in {'GeometryNodeRepeatInput', 'GeometryNodeSimulationInput'}:
        for sock in node.outputs:
            # Filtramos los sockets automáticos de Blender
            if sock.name in {'Iteration', 'Iterations', 'Delta Time'}: continue
            if sock.type == 'VIRTUAL': continue
            
            detected.append({
                "name": sock.name, 
                "type": sock.bl_idname
            })
    return detected

def get_node_data(ng):
    data = { "name": ng.name, "nodes": [], "links": [], "interface": [] }
    
    # 1. Interfaz del Grupo
    for item in ng.interface.items_tree:
        if item.item_type == 'SOCKET':
            data["interface"].append({
                "name": item.name,
                "type": item.bl_socket_idname,
                "in_out": item.in_out
            })

    # 2. Nodos
    RELEVANT_PROPERTIES = [
        "operation", "use_clamp", "input_type", "domain", "data_type", 
        "mode", "distribution_method", "blend_type", "mix_mode", 
        "component", "axis", "factor_mode", "count_mode", "fill_type", 
        "resolution_mode", "solver", "target", "mapping_type"
    ]

    for node in ng.nodes:
        nd = {
            "name": node.name,
            "bl_idname": node.bl_idname,
            "label": node.label,
            # Guardamos posición y ancho (son coordenadas locales si tienen padre)
            "pos": [round(node.location.x, 1), round(node.location.y, 1)],
            "width": round(node.width, 1),
            "parent": node.parent.name if node.parent else None,
            "props": {},
            "inputs": {},
            "zone_items": inspect_zone_sockets(node)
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

    # 3. Links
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
#   LÓGICA DE RECONSTRUCCIÓN (IMPORT)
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

def inject_socket(nt, rep_in, rep_out, name, type_str):
    """Fuerza la creación de un socket conectando un nodo dummy"""
    dummy_id = 'FunctionNodeInputInt' # Default
    if 'Geometry' in type_str: dummy_id = 'GeometryNodeMeshLine'
    elif 'Vector' in type_str: dummy_id = 'FunctionNodeInputVector'
    elif 'Float' in type_str: dummy_id = 'FunctionNodeInputFloat'
    
    dummy = nt.nodes.new(dummy_id)
    try:
        # Conectar al socket virtual (último input del output node)
        virtual = rep_out.inputs[-1]
        link = nt.links.new(dummy.outputs[0], virtual)
        
        # Renombrar los sockets creados (que serán los penúltimos ahora)
        # Nota: Blender puede añadir sufijos si el nombre existe, no es crítico.
        rep_out.inputs[-2].name = name
        rep_in.outputs[-2].name = name
        
        nt.links.remove(link)
    except: pass
    nt.nodes.remove(dummy)

def reconstruct_from_data(data, target_obj):
    group_name = data.get("name", "Imported") + "_JSON"
    if group_name in bpy.data.node_groups:
        bpy.data.node_groups.remove(bpy.data.node_groups[group_name])
    
    nt = bpy.data.node_groups.new(name=group_name, type='GeometryNodeTree')
    nt.interface.clear()
    
    nodes_map = {}
    frames_map = {}
    
    # Diccionarios para diferir la posición y el parentesco
    pending_pos = {}   # {node_name: (pos, width)}
    pending_parent = {} # {child_name: parent_name}
    
    # 1. Interfaz
    if "interface" in data:
        for item in data["interface"]:
            nt.interface.new_socket(name=item["name"], in_out=item["in_out"], socket_type=item["type"])
    else:
        # Fallback seguro
        nt.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
        nt.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')

    # 2. CREAR NODOS (Sin moverlos aún)
    for n_data in data["nodes"]:
        try:
            node = nt.nodes.new(n_data["bl_idname"])
            node.name = n_data["name"]
            if n_data["label"]: node.label = n_data["label"]
            
            # Guardamos datos para luego
            nodes_map[n_data["name"]] = node
            pending_pos[n_data["name"]] = (n_data["pos"], n_data["width"])
            
            if n_data["bl_idname"] == 'NodeFrame':
                frames_map[n_data["name"]] = node
            
            if n_data["parent"]:
                pending_parent[n_data["name"]] = n_data["parent"]

            # Propiedades
            for k, v in n_data["props"].items():
                if hasattr(node, k):
                    try: setattr(node, k, v)
                    except: pass
            
            # Inputs
            for k, v in n_data["inputs"].items():
                safe_set_val(node, int(k), v)
                
        except Exception as e:
            print(f"Error creando nodo {n_data.get('name')}: {e}")

    # 3. CONFIGURAR ZONAS (Inyección)
    for n_data in data["nodes"]:
        if n_data.get("zone_items") and n_data["bl_idname"] == 'GeometryNodeRepeatInput':
            rep_in = nodes_map.get(n_data["name"])
            # Buscar Output pareja por convención de nombre
            out_name = n_data["name"].replace("Input", "Output")
            rep_out = nodes_map.get(out_name)
            
            if rep_in and rep_out:
                try: rep_in.pair_with_output(rep_out)
                except: pass
                
                # Inyectamos los sockets del JSON
                for item in n_data["zone_items"]:
                    inject_socket(nt, rep_in, rep_out, item["name"], item["type"])

    # 4. EMPARENTAR (CRÍTICO: Hacer esto ANTES de posicionar)
    for child_name, parent_name in pending_parent.items():
        if child_name in nodes_map and parent_name in frames_map:
            nodes_map[child_name].parent = frames_map[parent_name]

    # 5. POSICIONAR (CRÍTICO: Hacer esto AL FINAL)
    # Ahora que los padres están asignados, las coordenadas locales funcionan bien
    for name, (pos, width) in pending_pos.items():
        if name in nodes_map:
            nodes_map[name].location = pos
            nodes_map[name].width = width

    # 6. CONEXIONES
    for link in data["links"]:
        try:
            src = nodes_map.get(link["from"])
            dst = nodes_map.get(link["to"])
            if src and dst:
                nt.links.new(src.outputs[link["from_idx"]], dst.inputs[link["to_idx"]])
        except: pass

    # Aplicar
    mod = target_obj.modifiers.new(name="GN2JSON Import", type='NODES')
    mod.node_group = nt


# ==============================================================================
#   INTERFAZ DE USUARIO (ADDON)
# ==============================================================================

class GN2JSON_OT_export(Operator, ExportHelper):
    """Extraer Geometry Nodes a JSON"""
    bl_idname = "gn2json.export"
    bl_label = "Exportar a JSON"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'}, maxlen=255)

    def execute(self, context):
        obj = context.active_object
        if not obj or not obj.modifiers.active or obj.modifiers.active.type != 'NODES':
            self.report({'ERROR'}, "Selecciona un objeto con Geometry Nodes activo")
            return {'CANCELLED'}

        try:
            data = get_node_data(obj.modifiers.active.node_group)
            with open(self.filepath, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=4)
            self.report({'INFO'}, f"Guardado: {self.filepath}")
            return {'FINISHED'}
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

class GN2JSON_OT_import(Operator, ImportHelper):
    """Recrear Geometry Nodes desde JSON"""
    bl_idname = "gn2json.import"
    bl_label = "Importar desde JSON"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'}, maxlen=255)

    def execute(self, context):
        obj = context.active_object
        if not obj:
            self.report({'ERROR'}, "Selecciona un objeto donde aplicar el modificador")
            return {'CANCELLED'}

        try:
            with open(self.filepath, 'r', encoding='utf-8') as f:
                data = json.load(f)
            reconstruct_from_data(data, obj)
            self.report({'INFO'}, "Modificador recreado exitosamente")
            return {'FINISHED'}
        except Exception as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}

class GN2JSON_PT_panel(Panel):
    bl_label = "GN2JSON"
    bl_idname = "GN2JSON_PT_panel"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'GN2JSON'

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.operator("gn2json.export", text="Exportar JSON", icon='EXPORT')
        col.separator()
        col.operator("gn2json.import", text="Importar JSON", icon='IMPORT')

classes = (GN2JSON_OT_export, GN2JSON_OT_import, GN2JSON_PT_panel)

def register():
    for cls in classes: bpy.utils.register_class(cls)

def unregister():
    for cls in reversed(classes): bpy.utils.unregister_class(cls)

if __name__ == "__main__":
    register()