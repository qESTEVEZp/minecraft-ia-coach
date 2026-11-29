import sys as _sys
for _stream in (getattr(_sys, "stdout", None), getattr(_sys, "stderr", None)):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import glob
import json
import logging
import os
from rag_engine import MotorRAG
_MOTOR_RAG = None
# --- RAZONAMIENTO OFFLINE LOCAL (RAG + SQLITE) ---
def _responder_offline_local(consulta_texto, db_ruta="data/minecraft_coach.db"):
    import os, re, sqlite3
    q = (consulta_texto or "").strip()
    q_low = q.lower()
    partes = []
    fuentes = []

    # A) Consultar SQLite local (items y recetas)
    try:
        if os.path.exists(db_ruta):
            conn = sqlite3.connect(db_ruta)
            cur = conn.cursor()
            tablas = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            palabras = [w for w in re.findall(r"[a-z0-9??????]+", q_low) if len(w) >= 3]
            if "items" in tablas and palabras:
                for p_w in palabras[:4]:
                    rows = cur.execute(
                        "SELECT nombre, categoria, altura_y, notas FROM items WHERE lower(nombre) LIKE ? OR lower(notas) LIKE ? LIMIT 2",
                        (f"%{p_w}%", f"%{p_w}%"),
                    ).fetchall()
                    for nom, cat, alt, nots in rows:
                        partes.append(f"- **{nom.title()}** ({cat}): {nots} {f'[Altura: {alt}]' if alt else ''}".strip())
                        fuentes.append("sqlite:items")
            if "recetas" in tablas and palabras:
                for p_w in palabras[:4]:
                    rows = cur.execute(
                        "SELECT resultado, ingredientes, estacion FROM recetas WHERE lower(resultado) LIKE ? OR lower(ingredientes) LIKE ? LIMIT 2",
                        (f"%{p_w}%", f"%{p_w}%"),
                    ).fetchall()
                    for res, ing, est in rows:
                        partes.append(f"- **Receta de {res}** ({est}): {ing}")
                        fuentes.append("sqlite:recetas")
            conn.close()
    except Exception:
        pass

    # B) Consultar documentos locales en docs_rag/
    try:
        rag = MotorRAG("docs_rag")
        hits = rag.buscar(q, top_k=3) if q else []
        for h in (hits or []):
            src = h.get("fuente", "docs_rag") if isinstance(h, dict) else "docs_rag"
            body_txt = (h.get("texto", "") if isinstance(h, dict) else str(h)).strip()
            if body_txt:
                partes.append(f"[{src}] {body_txt[:420]}")
                fuentes.append(str(src))
    except Exception:
        pass

    # C) Razonamiento estructurado local si no hubo coincidencias exactas
    if not partes:
        if any(k in q_low for k in ("diamante", "minar", "altura", "y =", "y=")):
            partes.append("En Minecraft Java, la mayor concentracion de diamantes esta en capas profundas (alrededor de Y = -58 a -54, minimo cerca de Y = -59). Usa pico de hierro o superior e ilumina tuneles.")
        elif any(k in q_low for k in ("craft", "receta", "hacer", "pico", "horno")):
            partes.append("Para craftear en modo offline: revisa materiales base en mesa de crafteo (3x3) o inventario (2x2), priorizando herramientas de piedra/hierro y antorchas para exploracion segura.")
        else:
            partes.append(f"Modo offline activo sin LLM externo. Consulta analizada: '{q}'. Revisa la base local de items/recetas y las guias en docs_rag/ para referencias de supervivencia y arquitectura.")
        fuentes.append("razonamiento_local")

    # D) Registrar consulta en historial_offline si existe la tabla
    try:
        if os.path.exists(db_ruta):
            conn = sqlite3.connect(db_ruta)
            cur = conn.cursor()
            tablas = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "historial_offline" in tablas and q:
                respuesta_final = "\n".join(dict.fromkeys(partes))
                cur.execute(
                    "INSERT INTO historial_offline (pregunta, respuesta, fuente) VALUES (?, ?, ?)",
                    (q[:500], respuesta_final[:2000], ", ".join(dict.fromkeys(fuentes))[:200]),
                )
                conn.commit()
            conn.close()
    except Exception:
        pass

    return "\n".join(dict.fromkeys(partes))

def obtener_motor_rag():
    global _MOTOR_RAG
    if _MOTOR_RAG is None:
        _MOTOR_RAG = MotorRAG('docs_rag')
    return _MOTOR_RAG
import re
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
try:
    from langchain_core.messages import SystemMessage, HumanMessage
except ImportError:
    class _Msg:
        def __init__(self, content=""):
            self.content = content
    class SystemMessage(_Msg):
        pass
    class HumanMessage(_Msg):
        pass
import minecraft_ai_coach as core
try:
    import idioma_minecraft as i18n_mc
except Exception:
    i18n_mc = None
try:
    import agente_cognitivo as agente_ai
except Exception:
    agente_ai = None
try:
    from config import rutas_base_minecraft
except Exception:
    def rutas_base_minecraft():
        return []
log = logging.getLogger(__name__)
TRADUCCIONES_ES_MX = {
    "dirt": "Tierra", "grass_block": "Bloque de pasto", "coarse_dirt": "Tierra infértil",
    "cobblestone": "Piedra labrada", "cobbled_deepslate": "Pizarra profunda labrada",
    "stone": "Piedra", "deepslate": "Pizarra profunda", "granite": "Granito",
    "diorite": "Diorita", "andesite": "Andesita", "tuff": "Toba",
    "sand": "Arena", "red_sand": "Arena roja", "gravel": "Grava", "clay_ball": "Bola de arcilla",
    "crafting_table": "Mesa de trabajo", "furnace": "Horno", "blast_furnace": "Alto horno",
    "smoker": "Ahumador", "chest": "Cofre", "ender_chest": "Cofre de Ender",
    "barrel": "Barril", "anvil": "Yunque", "enchanting_table": "Mesa de encantamientos",
    "bookshelf": "Librero", "lectern": "Atril", "smithing_table": "Mesa de herrería",
    "grindstone": "Afiladora", "stonecutter": "Cortapiedras", "brewing_stand": "Soporte para pociones",
    "stick": "Palo", "torch": "Antorcha", "soul_torch": "Antorcha de almas",
    "coal": "Carbón", "charcoal": "Carbón vegetal", "raw_iron": "Hierro crudo",
    "iron_ingot": "Lingote de hierro", "iron_nugget": "Pepita de hierro", "iron_block": "Bloque de hierro",
    "raw_gold": "Oro crudo", "gold_ingot": "Lingote de oro", "gold_nugget": "Pepita de oro",
    "gold_block": "Bloque de oro", "raw_copper": "Cobre crudo", "copper_ingot": "Lingote de cobre",
    "diamond": "Diamante", "diamond_block": "Bloque de diamante", "emerald": "Esmeralda",
    "lapis_lazuli": "Lapislázuli", "redstone": "Polvo de redstone", "quartz": "Cuarzo del Nether",
    "obsidian": "Obsidiana", "crying_obsidian": "Obsidiana llorosa", "ancient_debris": "Escombros ancestrales",
    "netherite_scrap": "Fragmento de netherita", "netherite_ingot": "Lingote de netherita",
    "flint": "Pedernal", "flint_and_steel": "Mechero", "bucket": "Cubeta",
    "water_bucket": "Cubeta con agua", "lava_bucket": "Cubeta con lava", "shield": "Escudo",
    "bow": "Arco", "crossbow": "Ballesta", "arrow": "Flecha", "shears": "Tijeras",
    "compass": "Brújula", "clock": "Reloj", "spyglass": "Catalejo", "lead": "Rienda",
    "name_tag": "Etiqueta", "saddle": "Montura", "bone": "Hueso", "bone_meal": "Polvo de hueso",
    "string": "Hilo", "feather": "Pluma", "gunpowder": "Pólvora", "leather": "Cuero",
    "sugar_cane": "Caña de azúcar", "sugar": "Azúcar", "paper": "Papel", "book": "Libro",
    "wheat": "Trigo", "wheat_seeds": "Semillas de trigo", "bread": "Pan", "hay_block": "Paca de heno", "short_grass": "Pasto corto", "tall_grass": "Pasto alto",
    "apple": "Manzana", "golden_apple": "Manzana dorada", "carrot": "Zanahoria",
    "golden_carrot": "Zanahoria dorada", "potato": "Papa", "baked_potato": "Papa horneada",
    "beef": "Filete crudo", "cooked_beef": "Filete cocido", "porkchop": "Chuleta cruda",
    "cooked_porkchop": "Chuleta cocida", "chicken": "Pollo crudo", "cooked_chicken": "Pollo cocido",
    "mutton": "Cordero crudo", "cooked_mutton": "Cordero cocido", "cod": "Bacalao crudo",
    "cooked_cod": "Bacalao cocido", "salmon": "Salmón crudo", "cooked_salmon": "Salmón cocido",
    "rotten_flesh": "Carne podrida", "spider_eye": "Ojo de araña", "ender_pearl": "Perla de Ender",
    "ender_eye": "Ojo de Ender", "blaze_rod": "Vara de blaze", "blaze_powder": "Polvo de blaze",
    "ghast_tear": "Lágrima de ghast", "magma_cream": "Crema de magma", "nether_wart": "Verruga del Nether",
    "slime_ball": "Bola de slime", "prismarine_crystals": "Cristales de prismarina",
    "prismarine_shard": "Fragmento de prismarina", "heart_of_the_sea": "Corazón del mar",
    "nautilus_shell": "Caparazón de nautilo", "totem_of_undying": "Tótem de la inmortalidad",
    "elytra": "Élitros", "firework_rocket": "Cohete pirotécnico", "glass": "Cristal",
    "glass_bottle": "Frasco de cristal", "potion": "Poción", "experience_bottle": "Frasco con experiencia"
}
MADERAS_ES = {
    "oak": "roble", "spruce": "abeto", "birch": "abedul", "jungle": "jungla",
    "acacia": "acacia", "dark_oak": "roble oscuro", "mangrove": "mangle",
    "cherry": "cerezo", "bamboo": "bambú", "crimson": "carmesí", "warped": "distorsionado"
}
MATERIALES_ES = {
    "wooden": "madera", "stone": "piedra", "iron": "hierro",
    "golden": "oro", "diamond": "diamante", "netherite": "netherita", "leather": "cuero"
}
COLORES_ES = {
    "white": "blanca", "orange": "naranja", "magenta": "magenta", "light_blue": "azul claro",
    "yellow": "amarilla", "lime": "verde lima", "pink": "rosa", "gray": "gris",
    "light_gray": "gris claro", "cyan": "cian", "purple": "morada", "blue": "azul",
    "brown": "café", "green": "verde", "red": "roja", "black": "negra"
}
_CACHE_ITEMS_SQL = {}
def cargar_cache_items_sql():
    if _CACHE_ITEMS_SQL:
        return
    try:
        conn = core.conectar_sql()
        cur = conn.cursor()
        cur.execute("SELECT id_item, nombre_display FROM items")
        for r in cur.fetchall():
            _CACHE_ITEMS_SQL[r["id_item"]] = r["nombre_display"]
        conn.close()
    except Exception as e:
        log.warning("Error silenciado en cargar_cache_items_sql: %s", e)
_IDIOMA_ACTIVO_CODE = "es_mx"
_CATALOGO_MOJANG_OFICIAL = {}
def inicializar_app():
    """Tareas de arranque con efectos secundarios (BD, idioma, texturas). Solo se llama al ejecutar el servidor."""
    global _IDIOMA_ACTIVO_CODE, _CATALOGO_MOJANG_OFICIAL
    if agente_ai is not None and hasattr(agente_ai, 'inicializar_tablas_memoria'):
        agente_ai.inicializar_tablas_memoria()
    if i18n_mc is not None and hasattr(i18n_mc, 'sincronizar_bd_con_idioma'):
        i18n_mc.sincronizar_bd_con_idioma()
    _IDIOMA_ACTIVO_CODE = i18n_mc.detectar_idioma_juego() if (i18n_mc is not None and hasattr(i18n_mc, 'detectar_idioma_juego')) else 'es_mx'
    _CATALOGO_MOJANG_OFICIAL = i18n_mc.cargar_diccionario_mojang(_IDIOMA_ACTIVO_CODE) if (i18n_mc is not None and hasattr(i18n_mc, 'cargar_diccionario_mojang')) else {}
    inicializar_indice_texturas()
def refrescar_idioma_juego():
    global _IDIOMA_ACTIVO_CODE, _CATALOGO_MOJANG_OFICIAL, _CACHE_ITEMS_SQL
    nuevo_lang = i18n_mc.detectar_idioma_juego()
    if nuevo_lang != _IDIOMA_ACTIVO_CODE or not _CATALOGO_MOJANG_OFICIAL:
        _IDIOMA_ACTIVO_CODE = nuevo_lang
        _CATALOGO_MOJANG_OFICIAL = i18n_mc.cargar_diccionario_mojang(nuevo_lang)
        _CACHE_ITEMS_SQL = {}
        if i18n_mc is not None and hasattr(i18n_mc, 'sincronizar_bd_con_idioma'):
            i18n_mc.sincronizar_bd_con_idioma()
def traducir_item_es(item_id: str) -> str:
    clean = item_id.replace("minecraft:", "").strip().lower()
    if clean in _CATALOGO_MOJANG_OFICIAL:
        return _CATALOGO_MOJANG_OFICIAL[clean]
    if clean in TRADUCCIONES_ES_MX:
        return TRADUCCIONES_ES_MX[clean]
    for mad_en, mad_es in MADERAS_ES.items():
        if clean == f"{mad_en}_log": return f"Tronco de {mad_es}"
        if clean == f"stripped_{mad_en}_log": return f"Tronco de {mad_es} sin corteza"
        if clean == f"{mad_en}_planks": return f"Tablones de {mad_es}"
        if clean == f"{mad_en}_sapling": return f"Brote de {mad_es}"
        if clean == f"{mad_en}_leaves": return f"Hojas de {mad_es}"
        if clean == f"{mad_en}_door": return f"Puerta de {mad_es}"
        if clean == f"{mad_en}_trapdoor": return f"Escotilla de {mad_es}"
        if clean == f"{mad_en}_fence": return f"Valla de {mad_es}"
        if clean == f"{mad_en}_stairs": return f"Escaleras de {mad_es}"
        if clean == f"{mad_en}_slab": return f"Losa de {mad_es}"
        if clean == f"{mad_en}_boat": return f"Bote de {mad_es}"
    for mat_en, mat_es in MATERIALES_ES.items():
        if clean == f"{mat_en}_pickaxe": return f"Pico de {mat_es}"
        if clean == f"{mat_en}_axe": return f"Hacha de {mat_es}"
        if clean == f"{mat_en}_sword": return f"Espada de {mat_es}"
        if clean == f"{mat_en}_shovel": return f"Pala de {mat_es}"
        if clean == f"{mat_en}_hoe": return f"Azada de {mat_es}"
        if clean == f"{mat_en}_helmet": return f"Casco de {mat_es}"
        if clean == f"{mat_en}_chestplate": return f"Pechera de {mat_es}"
        if clean == f"{mat_en}_leggings": return f"Pantalones de {mat_es}"
        if clean == f"{mat_en}_boots": return f"Botas de {mat_es}"
    for col_en, col_es in COLORES_ES.items():
        if clean == f"{col_en}_bed": return f"Cama {col_es}"
        if clean == f"{col_en}_wool": return f"Lana {col_es}"
        if clean == f"{col_en}_carpet": return f"Alfombra {col_es}"
    if clean.endswith("_ore"):
        base = clean.replace("deepslate_", "").replace("_ore", "")
        nombres_mena = {"iron": "hierro", "gold": "oro", "copper": "cobre", "coal": "carbón", "diamond": "diamante", "emerald": "esmeralda", "lapis": "lapislázuli", "redstone": "redstone"}
        return f"Mena de {nombres_mena.get(base, base)}"
    cargar_cache_items_sql()
    if clean in _CACHE_ITEMS_SQL and _CACHE_ITEMS_SQL[clean]:
        return _CACHE_ITEMS_SQL[clean]
    return clean.replace("_", " ").capitalize()
def traducir_inventario_dict(inv: dict) -> dict:
    salida = {}
    for k, v in (inv or {}).items():
        nombre_es = traducir_item_es(k)
        salida[nombre_es] = salida.get(nombre_es, 0) + v
    return salida
DICCIONARIO_BUSQUEDA_ES = {
    "mesa": "crafting_table", "trabajo": "crafting_table", "crafteo": "crafting_table",
    "horno": "furnace", "alto horno": "blast_furnace", "ahumador": "smoker",
    "pico": "pickaxe", "espada": "sword", "hacha": "axe", "pala": "shovel", "azada": "hoe",
    "escudo": "shield", "cubeta": "bucket", "cubo": "bucket", "balde": "bucket",
    "cama": "bed", "cofre": "chest", "antorcha": "torch", "palo": "stick", "palos": "stick",
    "tablones": "planks", "tablon": "planks", "madera": "planks",
    "casco": "helmet", "pechera": "chestplate", "pantalones": "leggings", "botas": "boots",
    "arco": "bow", "flecha": "arrow", "yunque": "anvil", "encantamientos": "enchanting_table",
    "librero": "bookshelf", "libro": "book", "papel": "paper", "brujula": "compass",
    "reloj": "clock", "mechero": "flint_and_steel", "tijeras": "shears", "bote": "boat",
    "piston": "piston", "tolva": "hopper", "observador": "observer", "comparador": "comparator",
    "repetidor": "repeater", "tnt": "tnt", "ojo de ender": "ender_eye", "maza": "mace",
    "soporte": "brewing_stand", "pociones": "brewing_stand", "catalejo": "spyglass"
}
PATRONES_COMPUESTOS_ES = [
    ("pico de netherita", "netherite_pickaxe"), ("pico de diamante", "diamond_pickaxe"),
    ("pico de hierro", "iron_pickaxe"), ("pico de piedra", "stone_pickaxe"), ("pico de madera", "wooden_pickaxe"),
    ("espada de netherita", "netherite_sword"), ("espada de diamante", "diamond_sword"),
    ("espada de hierro", "iron_sword"), ("espada de piedra", "stone_sword"), ("espada de madera", "wooden_sword"),
    ("hacha de hierro", "iron_axe"), ("hacha de piedra", "stone_axe"), ("hacha de madera", "wooden_axe"),
    ("pala de hierro", "iron_shovel"), ("pala de piedra", "stone_shovel"),
    ("mesa de trabajo", "crafting_table"), ("mesa de crafteo", "crafting_table"),
    ("alto horno", "blast_furnace"), ("mesa de encantamientos", "enchanting_table"),
    ("ojo de ender", "ender_eye"), ("pedernal y acero", "flint_and_steel"), ("mechero", "flint_and_steel"),
    ("escudo", "shield"), ("cubeta", "bucket"), ("cubo", "bucket"), ("horno", "furnace"),
    ("antorcha", "torch"), ("antorchas", "torch"), ("cama", "white_bed"), ("cofre", "chest"),
    ("palos", "stick"), ("palo", "stick"), ("tablones", "oak_planks"), ("yunque", "anvil"),
    ("casco de hierro", "iron_helmet"), ("pechera de hierro", "iron_chestplate"),
    ("pantalones de hierro", "iron_leggings"), ("botas de hierro", "iron_boots")
]
def buscar_receta_visual_sql(texto_consulta: str) -> dict | None:
    q = (texto_consulta or "").lower().strip()
    if not q:
        return None
    # 1. Prioridad máxima: frases compuestas de herramientas, bloques funcionales y equipo
    for frase_es, item_id in PATRONES_COMPUESTOS_ES:
        if re.search(rf"\b{re.escape(frase_es)}\b", q):
            res_jei = consultar_jei_sql(item_id=item_id, modo="receta")
            if res_jei and res_jei.get("entradas"):
                primera = res_jei["entradas"][0]
                primera["id_resultado"] = item_id
                return primera
    # 2. Respaldo por tokens individuales si no hubo frase compuesta
    stop = {"como", "cómo", "hace", "hacer", "craftea", "crafteo", "fabrica", "fabricar", "donde", "dónde", "necesito", "para", "una", "uno", "unos", "unas", "los", "las", "del", "que", "qué", "con", "items", "tengo", "puedo", "diamante", "diamantes", "etapa"}
    tokens_raw = [t for t in re.findall(r"[a-záéíóúñ0-9_]+", q) if len(t) > 2 and t not in stop]
    tokens = [DICCIONARIO_BUSQUEDA_ES.get(t, t) for t in tokens_raw]
    for tok in tokens:
        res_jei = consultar_jei_sql(query=tok, modo="receta")
        if res_jei and res_jei.get("entradas") and res_jei["item_id"] != "crafting_table":
            primera = res_jei["entradas"][0]
            primera["id_resultado"] = res_jei["item_id"]
            return primera
    return None
_JAR_TEXTURAS_PATH = None
_INDICE_TEXTURAS_JAR = {}
_CACHE_PNG = {}
TEX_LOCK = threading.Lock()
def inicializar_indice_texturas():
    global _JAR_TEXTURAS_PATH, _INDICE_TEXTURAS_JAR
    if _INDICE_TEXTURAS_JAR:
        return
    patrones = [os.path.join(base, "versions", "*", "*.jar") for base in rutas_base_minecraft()]
    patrones.append(os.path.join(os.environ.get("APPDATA", ""), "PrismLauncher", "libraries",
                                 "com", "mojang", "minecraft", "*", "*.jar"))
    candidatos = []
    for p in patrones:
        candidatos.extend(glob.glob(p))
    candidatos = [c for c in candidatos if os.path.isfile(c) and "server" not in os.path.basename(c).lower()]
    candidatos.sort(key=os.path.getmtime, reverse=True)
    for jar in candidatos:
        try:
            with zipfile.ZipFile(jar, "r") as zf:
                nombres = zf.namelist()
                tex_files = [n for n in nombres if n.startswith("assets/minecraft/textures/") and n.endswith(".png")]
                if len(tex_files) > 200:
                    _JAR_TEXTURAS_PATH = jar
                    # Priorizar item/ y block/
                    for n in tex_files:
                        base = os.path.basename(n)[:-4]
                        if n.startswith("assets/minecraft/textures/item/"):
                            _INDICE_TEXTURAS_JAR[base] = n
                        elif n.startswith("assets/minecraft/textures/block/") and base not in _INDICE_TEXTURAS_JAR:
                            _INDICE_TEXTURAS_JAR[base] = n
                    # Segundo pase para sufijos (_front, _side, _top, _0)
                    for n in tex_files:
                        if n.startswith("assets/minecraft/textures/block/"):
                            base = os.path.basename(n)[:-4]
                            for suf in ("_front", "_side", "_top", "_still", "_0"):
                                if base.endswith(suf):
                                    clave = base[:-len(suf)]
                                    if clave not in _INDICE_TEXTURAS_JAR:
                                        _INDICE_TEXTURAS_JAR[clave] = n
                    print(f"🎨 Texturas reales cargadas: {len(_INDICE_TEXTURAS_JAR)} sprites desde {os.path.basename(jar)}")
                    return
        except Exception as e:
            log.warning("Error silenciado en inicializar_indice_texturas: %s", e)
            continue
    print("⚠️ No se encontró un .jar cliente de Minecraft con texturas; se usarán íconos de respaldo.")
def obtener_png_textura(item_id: str) -> bytes | None:
    clean = re.sub(r"[^a-z0-9_]", "", item_id.replace("minecraft:", "").lower())
    if not clean:
        return None
    if clean in _CACHE_PNG:
        return _CACHE_PNG[clean]
    if not _INDICE_TEXTURAS_JAR:
        inicializar_indice_texturas()
    if not _JAR_TEXTURAS_PATH or not _INDICE_TEXTURAS_JAR:
        return None
    ruta_zip = _INDICE_TEXTURAS_JAR.get(clean)
    if not ruta_zip:
        # Alias comunes entre ID de ítem y nombre de archivo de textura
        alias = {
            "crafting_table": "crafting_table_front",
            "furnace": "furnace_front",
            "blast_furnace": "blast_furnace_front",
            "smoker": "smoker_front",
            "chest": "oak_planks",
            "ender_chest": "obsidian",
            "water_bucket": "water_bucket",
            "lava_bucket": "lava_bucket",
            "grass_block": "grass_block_side",
            "hay_block": "hay_block_side",
            "tnt": "tnt_side",
            "bookshelf": "bookshelf",
            "enchanting_table": "enchanting_table_top",
        }
        ruta_zip = _INDICE_TEXTURAS_JAR.get(alias.get(clean, ""))
    if ruta_zip:
        try:
            with TEX_LOCK:
                with zipfile.ZipFile(_JAR_TEXTURAS_PATH, "r") as zf:
                    data = zf.read(ruta_zip)
                    _CACHE_PNG[clean] = data
                    return data
        except Exception as e:
            log.warning("Error silenciado en obtener_png_textura: %s", e)
    _CACHE_PNG[clean] = None
    return None
RECETAS_HORNO_JEI = [
    ("raw_iron", "iron_ingot", 1, "Funde Hierro crudo en un Horno o Alto horno."),
    ("iron_ore", "iron_ingot", 1, "Funde Mena de hierro en un Horno o Alto horno."),
    ("deepslate_iron_ore", "iron_ingot", 1, "Funde Mena de hierro de pizarra profunda en un Horno."),
    ("raw_gold", "gold_ingot", 1, "Funde Oro crudo en un Horno o Alto horno."),
    ("gold_ore", "gold_ingot", 1, "Funde Mena de oro en un Horno o Alto horno."),
    ("raw_copper", "copper_ingot", 1, "Funde Cobre crudo en un Horno o Alto horno."),
    ("copper_ore", "copper_ingot", 1, "Funde Mena de cobre en un Horno o Alto horno."),
    ("cobblestone", "stone", 1, "Funde Piedra labrada en un Horno para obtener Piedra lisa."),
    ("sand", "glass", 1, "Funde Arena en un Horno para fabricar Cristal."),
    ("oak_log", "charcoal", 1, "Quema Troncos en un Horno para hacer Carbón vegetal."),
    ("beef", "cooked_beef", 1, "Cocina Filete crudo en Horno, Ahumador o Fogata."),
    ("porkchop", "cooked_porkchop", 1, "Cocina Chuleta cruda en Horno, Ahumador o Fogata."),
    ("chicken", "cooked_chicken", 1, "Cocina Pollo crudo en Horno, Ahumador o Fogata."),
    ("mutton", "cooked_mutton", 1, "Cocina Cordero crudo en Horno, Ahumador o Fogata."),
    ("cod", "cooked_cod", 1, "Cocina Bacalao crudo en Horno, Ahumador o Fogata."),
    ("salmon", "cooked_salmon", 1, "Cocina Salmón crudo en Horno, Ahumador o Fogata."),
    ("potato", "baked_potato", 1, "Hornea Papa en Horno, Ahumador o Fogata."),
    ("ancient_debris", "netherite_scrap", 1, "Funde Escombros ancestrales (Y=15 del Nether) en Horno o Alto horno."),
    ("clay_ball", "brick", 1, "Funde Bola de arcilla en un Horno para hacer Ladrillos.")
]
GUIAS_OBTENCION_NATURAL = {
    "oak_log": "Tala árboles de roble en bosques o llanuras (con la mano o con un Hacha).",
    "birch_log": "Tala árboles de abedul en bosques de abedules o bosques templados.",
    "spruce_log": "Tala árboles de abeto en biomas de Taiga o montañas frías.",
    "cobblestone": "Pica Piedra subterránea con cualquier Pico (incluso Pico de madera).",
    "dirt": "Excava en la superficie de casi cualquier bioma con la mano o una Pala.",
    "sand": "Excava en playas, desiertos o fondos de ríos con una Pala.",
    "gravel": "Excava en cuevas, playas o ríos (tiene 10% de probabilidad de soltar Pedernal).",
    "coal": "Mina Mena de carbón en montañas o cuevas altas (capa Y=96 o Y=136) con cualquier Pico.",
    "raw_iron": "Se obtiene picando Mena de hierro (capa Y=16 o Y=232) con Pico de piedra o superior. Luego mételo en un Horno con carbón para obtener Lingote de hierro.",
    "iron_ore": "Pícalo con Pico de piedra o superior (capa Y=16 en cuevas o Y=232 en montañas) para obtener Hierro crudo, y fúndelo en un Horno.",
    "deepslate_iron_ore": "Pícalo en capas profundas (debajo de Y=0, ideal Y=-24 o Y=16) con Pico de piedra o superior para sacar Hierro crudo, y mételo al Horno para obtener Lingote de hierro.",
    "gold_ore": "Pícalo con Pico de hierro o superior (capa Y=-16) para obtener Oro crudo, y fúndelo en un Horno.",
    "deepslate_gold_ore": "Pícalo en capas profundas (capa Y=-16) con Pico de hierro o superior para obtener Oro crudo, y fúndelo en un Horno.",
    "copper_ore": "Pícalo con Pico de piedra o superior (capa Y=48) para obtener Cobre crudo, y fúndelo en un Horno.",
    "deepslate_copper_ore": "Pícalo con Pico de piedra o superior para obtener Cobre crudo, y fúndelo en un Horno.",
    "coal_ore": "Pícalo con cualquier Pico (capa Y=96 o Y=136) para obtener Carbón directamente.",
    "deepslate_coal_ore": "Pícalo con cualquier Pico para obtener Carbón directamente.",
    "diamond_ore": "Pícalo en capas profundas (Y=-58) únicamente con Pico de hierro, diamante o netherita.",
    "deepslate_diamond_ore": "Pícalo en capas profundas (Y=-58 o Y=-59) únicamente con Pico de hierro, diamante o netherita.",
    "raw_gold": "Mina Mena de oro (capa Y=-16 o en bioma Mesa/Badlands) usando Pico de hierro o superior.",
    "raw_copper": "Mina Mena de cobre (capa Y=48) usando Pico de piedra o superior.",
    "diamond": "Mina Mena de diamante en capas profundas (Y=-58 o Y=-59) usando Pico de hierro o diamante.",
    "redstone": "Mina Mena de redstone en capas profundas (Y=-59) usando Pico de hierro o superior.",
    "lapis_lazuli": "Mina Mena de lapislázuli (capa Y=0) usando Pico de piedra o superior.",
    "emerald": "Mina Mena de esmeralda en picos de montañas (Y=232) con Pico de hierro o comercia con aldeanos.",
    "obsidian": "Vierte Cubeta con agua sobre lava estática y pícala únicamente con Pico de diamante o netherita.",
    "string": "Derrota Arañas de noche o rompe telarañas en minas abandonadas con una espada o tijeras.",
    "leather": "Derrota Vacas, Caballos o Hoglins, o pesca en el agua.",
    "wool": "Usa Tijeras sobre una Oveja (da 1-3 de lana sin matarla) o derrótala.",
    "white_wool": "Usa Tijeras sobre una Oveja blanca o derrótala.",
    "sugar_cane": "Recoge Caña de azúcar junto a ríos o lagos (deja el bloque base para que vuelva a crecer).",
    "flint": "Pica Grava repetidamente (o usa una pala con Fortuna III) hasta que suelte Pedernal.",
    "ender_pearl": "Derrota Endermen de noche o en el Bosque Distorsionado del Nether, o trueca oro con Piglins.",
    "blaze_rod": "Derrota Blazes en los generadores de las Fortalezas del Nether."
}
def _formatear_fila_receta_jei(receta_row, cur) -> dict:
    cur.execute("SELECT item_ingrediente, cantidad_requerida FROM receta_ingredientes WHERE id_receta = ?", (receta_row["id_receta"],))
    ings = cur.fetchall()
    patron = (receta_row["patron_visual"] or "").strip()
    filas_raw = [f.strip() for f in patron.split("/") if f.strip()] if "/" in patron else ([patron] if patron else [])
    matriz_ids = [[c.strip() for c in f_str.split("|")] for f_str in filas_raw]
    num_filas = len(matriz_ids)
    num_cols = max((len(r) for r in matriz_ids), default=1)
    tam_grid = 2 if (num_filas <= 2 and num_cols <= 2 and num_filas > 0) else 3
    grid_norm = []
    for r_idx in range(tam_grid):
        fila_out = []
        for c_idx in range(tam_grid):
            raw_id = matriz_ids[r_idx][c_idx] if (r_idx < len(matriz_ids) and c_idx < len(matriz_ids[r_idx])) else ""
            clean_id = raw_id.replace("minecraft:", "").strip()
            if not clean_id or clean_id in ("-", "vacio", "vacío", "empty", "air", "none", "null"):
                fila_out.append({"id": "", "nombre": ""})
            else:
                fila_out.append({"id": clean_id, "nombre": traducir_item_es(clean_id)})
        grid_norm.append(fila_out)
    res_id = receta_row["item_resultado"].replace("minecraft:", "").strip()
    return {
        "tipo": "crafteo",
        "id_resultado": res_id,
        "nombre_resultado": traducir_item_es(res_id),
        "cantidad": receta_row["cantidad_resultado"],
        "tam_grid": tam_grid,
        "donde": "Inventario (E · 2×2)" if tam_grid == 2 else "Mesa de trabajo (3×3)",
        "grid": grid_norm,
        "ingredientes": [
            {"id": r["item_ingrediente"], "nombre": traducir_item_es(r["item_ingrediente"]), "cantidad": r["cantidad_requerida"]}
            for r in ings
        ]
    }
def consultar_jei_sql(query: str = "", item_id: str = "", modo: str = "receta") -> dict:
    conn = core.conectar_sql()
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('items', 'recetas', 'receta_ingredientes')")
    if len(cur.fetchall()) < 3:
        conn.close()
        return {"ok": False, "error": "Tablas JEI no inicializadas en SQLite.", "entradas": []}
    target_id = (item_id or "").replace("minecraft:", "").strip().lower()
    q = (query or "").strip().lower()
    ALIAS_DIRECTOS_JEI = {
        "hierro": "iron_ingot", "lingote de hierro": "iron_ingot",
        "oro": "gold_ingot", "lingote de oro": "gold_ingot",
        "cobre": "copper_ingot", "lingote de cobre": "copper_ingot",
        "netherita": "netherite_ingot", "lingote de netherita": "netherite_ingot",
        "carbon": "coal", "carbón": "coal",
        "diamante": "diamond", "esmeralda": "emerald",
        "piedra": "cobblestone", "madera": "oak_planks", "tablones": "oak_planks",
        "cristal": "glass", "vidrio": "glass", "pan": "bread", "cama": "white_bed"
    }
    if not target_id and q:
        if q in ALIAS_DIRECTOS_JEI:
            target_id = ALIAS_DIRECTOS_JEI[q]
        # 1. Buscar coincidencia exacta en diccionario oficial de Mojang
        if not target_id:
            for iid, nom in _CATALOGO_MOJANG_OFICIAL.items():
                if nom.lower() == q:
                    target_id = iid
                    break
        if not target_id:
            for iid, nom in _CATALOGO_MOJANG_OFICIAL.items():
                if len(q) >= 3 and q in nom.lower():
                    target_id = iid
                    break
        # 2. Buscar usando tokens del diccionario español
        if not target_id:
            stop = {"como", "cómo", "hace", "hacer", "craftea", "crafteo", "fabrica", "fabricar", "donde", "dónde", "conseguir", "obtener", "cerca", "cercana", "cercano", "encontrar", "necesito", "busco", "para", "una", "uno", "los", "las", "del", "que", "qué", "con", "horno"}
            tokens_raw = [t for t in re.findall(r"[a-záéíóúñ0-9_]+", q) if len(t) > 2 and t not in stop]
            tokens = [DICCIONARIO_BUSQUEDA_ES.get(t, t) for t in tokens_raw]
            mat_map = {"madera": "wooden", "piedra": "stone", "hierro": "iron", "oro": "golden", "diamante": "diamond", "netherita": "netherite", "cuero": "leather"}
            tool_map = {"pico": "pickaxe", "espada": "sword", "hacha": "axe", "pala": "shovel", "azada": "hoe", "casco": "helmet", "pechera": "chestplate", "pantalones": "leggings", "botas": "boots"}
            mf = next((v for k, v in mat_map.items() if k in tokens_raw), None)
            tf = next((v for k, v in tool_map.items() if k in tokens_raw), None)
            if mf and tf:
                tokens.insert(0, f"{mf}_{tf}")
            for tok in tokens:
                cur.execute("""
                    SELECT id_item FROM items
                    WHERE id_item = ? OR id_item LIKE ? OR LOWER(nombre_display) LIKE ?
                    ORDER BY CASE WHEN id_item = ? THEN 0 WHEN id_item LIKE ? THEN 1 ELSE 2 END, LENGTH(id_item) ASC
                    LIMIT 1
                """, (tok, f"%{tok}%", f"%{tok}%", tok, f"%{tok}%"))
                row_i = cur.fetchone()
                if row_i:
                    target_id = row_i["id_item"]
                    break
    if not target_id:
        target_id = "crafting_table"
    nombre_target = traducir_item_es(target_id)
    entradas = []
    if modo == "usos":
        # Buscar todas las recetas donde target_id es ingrediente
        cur.execute("""
            SELECT DISTINCT r.id_receta, r.item_resultado, r.cantidad_resultado, r.tipo_crafteo, r.patron_visual
            FROM receta_ingredientes ri
            JOIN recetas r ON ri.id_receta = r.id_receta
            WHERE ri.item_ingrediente = ?
            ORDER BY LENGTH(r.item_resultado) ASC
            LIMIT 25
        """, (target_id,))
        vistos_patron = set()
        for r in cur.fetchall():
            formateada = _formatear_fila_receta_jei(r, cur)
            firma = str([(c["id"]) for fila in formateada["grid"] for c in fila])
            if firma not in vistos_patron:
                vistos_patron.add(firma)
                entradas.append(formateada)
        # Verificar si además se puede fundir en un Horno
        for inp, outp, cant, desc in RECETAS_HORNO_JEI:
            if inp == target_id:
                entradas.insert(0, {
                    "tipo": "horno",
                    "id_entrada": inp,
                    "nombre_entrada": traducir_item_es(inp),
                    "id_resultado": outp,
                    "nombre_resultado": traducir_item_es(outp),
                    "cantidad": cant,
                    "donde": "Horno / Alto horno",
                    "descripcion": desc
                })
    else:
                # MODO RECETA ("R"): Cómo fabricar, fundir, cortar o mejorar target_id desde el .jar oficial
        cur.execute("""
            SELECT id_receta, archivo_origen, item_resultado, cantidad_resultado, tipo_crafteo, patron_visual, tiempo_ticks
            FROM recetas
            WHERE item_resultado = ?
            ORDER BY CASE WHEN archivo_origen NOT LIKE '%from_%' THEN 0 ELSE 1 END,
                     CASE tipo_crafteo
                        WHEN 'crafting_shaped' THEN 1
                        WHEN 'crafting_shapeless' THEN 2
                        WHEN 'smelting' THEN 3
                        WHEN 'blasting' THEN 4
                        WHEN 'smoking' THEN 5
                        WHEN 'stonecutting' THEN 6
                        WHEN 'smithing_transform' THEN 7
                        ELSE 8
                     END ASC
            LIMIT 20
        """, (target_id,))
        vistos_patron = set()
        for r in cur.fetchall():
            tc = r["tipo_crafteo"]
            if tc in ("smelting", "blasting", "smoking", "campfire_cooking"):
                inp_id = (r["patron_visual"] or "").strip()
                if not inp_id:
                    continue
                firma = f"horno:{inp_id}->{target_id}"
                if firma in vistos_patron:
                    continue
                vistos_patron.add(firma)
                est_map = {"smelting": "Horno", "blasting": "Alto horno", "smoking": "Ahumador", "campfire_cooking": "Fogata"}
                segs = round((r["tiempo_ticks"] or 200) / 20, 1)
                entradas.append({
                    "tipo": "horno",
                    "id_entrada": inp_id,
                    "nombre_entrada": traducir_item_es(inp_id),
                    "id_resultado": target_id,
                    "nombre_resultado": nombre_target,
                    "cantidad": r["cantidad_resultado"],
                    "donde": f"{est_map.get(tc, 'Horno')} ({segs}s)",
                    "descripcion": f"Coloca {traducir_item_es(inp_id)} en la ranura superior de un {est_map.get(tc, 'Horno')} con combustible para obtener {nombre_target}."
                })
            else:
                formateada = _formatear_fila_receta_jei(r, cur)
                if tc == "stonecutting":
                    formateada["donde"] = "Cortapiedras"
                elif tc == "smithing_transform":
                    formateada["donde"] = "Mesa de herrería"
                firma = f"{tc}:" + str([c["id"] for fila in formateada["grid"] for c in fila])
                if firma not in vistos_patron:
                    vistos_patron.add(firma)
                    entradas.append(formateada)
        # Si no tiene crafteo ni fundición (bloque natural/mineral), agregar tarjeta de recolección en el mundo
        if not entradas:
            guia_nat = GUIAS_OBTENCION_NATURAL.get(
                target_id,
                f"Se obtiene explorando el mundo, minando bloques o saqueando cofres de estructuras ({nombre_target})."
            )
            funde_a = next((outp for inp, outp, _, _ in RECETAS_HORNO_JEI if inp == target_id), None)
            entradas.append({
                "tipo": "recoleccion",
                "id_resultado": target_id,
                "nombre_resultado": nombre_target,
                "cantidad": 1,
                "donde": "Mundo / Recolección",
                "descripcion": guia_nat,
                "funde_a": funde_a,
                "funde_nombre": traducir_item_es(funde_a) if funde_a else ""
            })
    # Generar catálogo filtrable estilo panel derecho de JEI (máx 42 ítems)
    filtro_cat = q if (q and not item_id) else ""
    cur.execute("SELECT id_item, nombre_display FROM items ORDER BY id_item ASC")
    catalogo_jei = []
    for row in cur.fetchall():
        iid = row["id_item"]
        nom = traducir_item_es(iid)
        if filtro_cat and (filtro_cat not in nom.lower() and filtro_cat not in iid.lower()):
            continue
        catalogo_jei.append({"id": iid, "nombre": nom})
        if len(catalogo_jei) >= 42:
            break
    conn.close()
    return {
        "item_id": target_id,
        "item_nombre": nombre_target,
        "modo": modo,
        "entradas": entradas,
        "catalogo": catalogo_jei
    }
LOCK_ESTADO = threading.Lock()
_orig_obtener_tel_core = core.obtener_telemetria_completa
def _obtener_tel_segura_offline():
    if ESTADO_APP.get("modo_offline"):
        return {
            "x": ESTADO_APP.get("offline_x", 0),
            "y": 64,
            "z": ESTADO_APP.get("offline_z", 0),
            "vida": "Offline",
            "hambre": "Offline",
            "hora_ticks": 6000,
            "es_noche": False,
            "fase_dia": "Modo Offline",
            "inv_bolsillos": {},
            "inv_ender": {},
            "inv_cofres": {},
            "inv_total": {},
            "estado_cofres": "BD local (Offline)",
            "online": False,
        }
    return _orig_obtener_tel_core()
core.obtener_telemetria_completa = _obtener_tel_segura_offline
LOCK_LLM = threading.Lock()
ESTADO_APP = {
    "modo_invasivo": True,
    "modo_offline": True,
    "offline_x": 0,
    "offline_z": 0,
    "memoria": []
}
MAPA_BIOMAS_WEB = {
    "jungla": "jungle", "selva": "jungle", "bambu": "bamboo_jungle",
    "cerezo": "cherry_grove", "cerezos": "cherry_grove",
    "desierto": "desert", "mesa": "badlands", "arcilla": "badlands",
    "pantano": "swamp", "manglar": "mangrove_swamp",
    "nieve": "snowy_plains", "taiga": "taiga", "sabana": "savanna",
    "hongos": "mushroom_fields", "setas": "mushroom_fields",
    "oscuro": "deep_dark", "deep dark": "deep_dark",
    "cuevas frondosas": "lush_caves", "estalactitas": "dripstone_caves",
    "roble oscuro": "dark_forest", "abedul": "birch_forest", "oceano": "ocean"
}
HTML_DASHBOARD = r"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Minecraft IA Coach</title>
<style>
  :root {
    --rail-bg: #202c33;
    --panel-bg: #111b21;
    --panel-header: #202c33;
    --chat-bg: #0b141a;
    --bubble-out: #005c4b;
    --bubble-in: #202c33;
    --border: #2a3942;
    --wp-green: #00a884;
    --wp-green-hover: #06cf9c;
    --diamond: #53bdeb;
    --gold: #f59e0b;
    --red: #f15c6d;
    --text: #e9edef;
    --muted: #8696a0;
    --hover: #2a3942;
    --ink: #111b21;
    --font-ui: "Segoe UI Variable", "Segoe UI", system-ui, -apple-system, Roboto, "Helvetica Neue", Arial, sans-serif;
    --fs-xs: 0.7rem;
    --fs-sm: 0.78rem;
    --fs-base: 0.86rem;
    --fs-md: 0.94rem;
    --r-sm: 8px;
    --r-md: 10px;
    --r-pill: 999px;
    --focus: #53bdeb;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: var(--font-ui); }
  body { background: var(--chat-bg); color: var(--text); height: 100vh; height: 100dvh; display: flex; overflow: hidden; }
  /* 1. Barra Vertical de Íconos estilo WhatsApp Web */
  .wp-rail {
    width: 60px; min-width: 60px; background: var(--rail-bg);
    border-right: 1px solid var(--border);
    display: flex; flex-direction: column; align-items: center;
    padding: 12px 0; justify-content: space-between; z-index: 30;
  }
  .rail-group { display: flex; flex-direction: column; align-items: center; gap: 10px; width: 100%; }
  .rail-btn {
    width: 42px; height: 42px; border-radius: 50%; border: none;
    background: transparent; color: var(--muted); cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    position: relative; transition: background 0.18s, color 0.18s;
  }
  .rail-btn:hover { background: var(--hover); color: var(--text); }
  .rail-btn.active { background: var(--hover); color: var(--text); }
  .rail-btn svg { width: 22px; height: 22px; fill: currentColor; }
  .rail-badge {
    position: absolute; top: 2px; right: 1px;
    background: var(--wp-green); color: var(--ink);
    font-size: var(--fs-xs); font-weight: 800;
    padding: 1px 5px; border-radius: var(--r-pill); line-height: 1.2;
    border: 2px solid var(--rail-bg);
  }
  .rail-dot {
    position: absolute; top: 5px; right: 5px;
    width: 9px; height: 9px; border-radius: 50%;
    background: var(--wp-green); border: 2px solid var(--rail-bg);
  }
  .rail-divider { width: 28px; height: 1px; background: var(--border); margin: 4px 0; }
  /* 2. Panel Lateral Desplegable tipo Lista de Chats */
  .wp-drawer {
    position: relative; width: 345px; min-width: 345px; background: var(--panel-bg);
    border-right: 1px solid var(--border);
    display: flex; flex-direction: column; overflow: hidden;
    transition: width 0.2s ease, min-width 0.2s ease, opacity 0.15s ease;
  }
  .wp-drawer.collapsed { width: 0; min-width: 0; border-right: none; opacity: 0; pointer-events: none; }
  .drawer-header {
    height: 60px; min-height: 60px; padding: 0 16px;
    background: var(--panel-bg); border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between;
  }
  .drawer-header h2 { font-size: 1.12rem; font-weight: 700; color: var(--text); }
  .drawer-body { padding: 12px 14px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 12px; }
  .drawer-view { display: none; flex-direction: column; gap: 12px; }
  .drawer-view.active { display: flex; }
  /* Tarjetas internas del Drawer */
  .wp-card { background: var(--rail-bg); border-radius: var(--r-md); padding: 11px 12px; border: 1px solid rgba(255,255,255,0.04); }
  .wp-card h3 { font-size: var(--fs-sm); color: var(--wp-green); margin-bottom: 8px; }
  .tags { display: flex; flex-wrap: wrap; gap: 6px; }
  .tag { background: var(--panel-bg); border: 1px solid var(--border); padding: 4px 8px; border-radius: var(--r-sm); font-size: var(--fs-sm); color: var(--text); }
  .tag span { color: var(--wp-green); font-weight: 700; }
  .btn-wp {
    background: var(--wp-green); color: var(--ink); border: none;
    padding: 6px 12px; border-radius: var(--r-pill); font-size: var(--fs-sm);
    font-weight: 700; cursor: pointer; transition: 0.15s;
  }
  .btn-wp:hover { background: var(--wp-green-hover); }
  .btn-wp-ghost {
    background: var(--hover); color: var(--text); border: 1px solid var(--border);
    padding: 5px 10px; border-radius: var(--r-pill); font-size: var(--fs-sm); font-weight: 600; cursor: pointer;
  }
  .btn-wp-ghost:hover { border-color: var(--wp-green); }
  /* Mesa de Crafteo Visual dentro del Drawer */
  .mc-bench {
    background: #c6c6c6; border: 3px solid #373737; border-top-color: #fff; border-left-color: #fff;
    border-radius: var(--r-md); padding: 11px; color: #1e1e1e; box-shadow: inset 0 0 0 2px #8b8b8b;
  }
  .mc-bench-title { font-size: var(--fs-base); font-weight: 800; color: #222; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }
  .mc-bench-area { display: flex; align-items: center; justify-content: center; gap: 10px; margin: 6px 0; }
  .mc-grid { display: grid; gap: 4px; background: #8b8b8b; padding: 4px; border: 2px solid #373737; border-right-color: #fff; border-bottom-color: #fff; }
    .mc-slot {
    width: 52px; height: 52px; background: #8b8b8b;
    border: 2px solid #373737; border-right-color: #fff; border-bottom-color: #fff;
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    position: relative; padding: 2px; text-align: center; transition: 0.1s;
  }
  .mc-slot.clickable { cursor: pointer; }
  .mc-slot.clickable:hover { background: #a8a8a8; transform: scale(1.04); z-index: 2; }
  .jei-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 6px; background: var(--rail-bg); padding: 7px 9px; border-radius: var(--r-md); border: 1px solid var(--border); }
  .jei-item-head { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .jei-item-head img { width: 26px; height: 26px; image-rendering: pixelated; }
  .jei-item-title { font-size: var(--fs-base); font-weight: 700; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .jei-modes { display: flex; gap: 4px; flex-shrink: 0; }
  .jei-mode-btn { background: var(--panel-bg); border: 1px solid var(--border); color: var(--muted); padding: 4px 8px; border-radius: var(--r-sm); font-size: var(--fs-xs); font-weight: 700; cursor: pointer; }
  .jei-mode-btn.active { background: var(--wp-green); color: var(--ink); border-color: var(--wp-green); }
  .jei-pager { display: flex; align-items: center; justify-content: space-between; background: #9e9e9e; padding: 4px 8px; border-radius: var(--r-sm); margin-bottom: 8px; font-size: var(--fs-xs); font-weight: 800; color: #1f1f1f; }
  .jei-pager button { background: #373737; color: #fff; border: none; border-radius: var(--r-sm); padding: 2px 8px; cursor: pointer; font-weight: 800; }
  .jei-pager button:disabled { opacity: 0.35; cursor: default; }
  .furnace-col { display: flex; flex-direction: column; align-items: center; gap: 4px; }
  .furnace-flame { font-size: 1.25rem; line-height: 1; }
  .jei-catalog-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 4px; background: #8b8b8b; padding: 5px; border: 2px solid #373737; border-right-color: #fff; border-bottom-color: #fff; border-radius: var(--r-sm); }
  .jei-cat-cell { aspect-ratio: 1; background: #8b8b8b; border: 1px solid #555; display: flex; align-items: center; justify-content: center; cursor: pointer; position: relative; }
  .jei-cat-cell:hover { background: #b5b5b5; border-color: #fff; }
  .jei-cat-cell img { width: 28px; height: 28px; image-rendering: pixelated; }
  .tag-clickable { cursor: pointer; transition: 0.15s; }
  .tag-clickable:hover { border-color: var(--wp-green); background: var(--hover); }
  .mc-slot-result { width: 62px; height: 62px; background: #969696; }
  .mc-tex { width: 30px; height: 30px; image-rendering: pixelated; object-fit: contain; }
  .mc-slot-result .mc-tex { width: 36px; height: 36px; }
  .mc-slot-label { font-size: var(--fs-xs); font-weight: 700; color: #111; line-height: 1.05; max-width: 100%; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; margin-top: 2px; }
  .mc-count { position: absolute; bottom: 2px; right: 4px; font-size: var(--fs-sm); font-weight: 900; color: #fff; text-shadow: 1px 1px 0 #111; }
  .mc-arrow { font-size: 1.4rem; font-weight: 900; color: #4b4b4b; }
  /* Buscadores y Radar */
  .wp-search { display: flex; gap: 6px; }
  .wp-search input {
    flex: 1; background: var(--rail-bg); border: none; color: var(--text);
    padding: 8px 12px; border-radius: var(--r-sm); font-size: var(--fs-base); outline: none;
  }
  .radar-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .radar-btn {
    background: var(--rail-bg); border: 1px solid transparent; color: var(--text);
    padding: 8px 9px; border-radius: var(--r-sm); font-size: var(--fs-sm); cursor: pointer; text-align: left;
  }
  .radar-btn:hover { background: var(--hover); border-color: var(--wp-green); }
  .radar-result { background: rgba(0, 168, 132, 0.12); border: 1px solid rgba(0, 168, 132, 0.4); color: var(--text); padding: 9px; border-radius: var(--r-sm); font-size: var(--fs-base); line-height: 1.4; }
  /* 3. Área Principal de Chat tipo WhatsApp */
  .wp-chat { flex: 1; display: flex; flex-direction: column; background: var(--chat-bg); min-width: 0; position: relative; }
  .chat-header {
    height: 60px; min-height: 60px; background: var(--panel-header);
    border-bottom: 1px solid var(--border); padding: 0 18px;
    display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }
  .contact-info { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .avatar {
    width: 40px; height: 40px; border-radius: 50%; background: var(--wp-green);
    color: var(--ink); display: flex; align-items: center; justify-content: center;
    font-size: 1.25rem; font-weight: 800; flex-shrink: 0;
  }
  .contact-text { min-width: 0; }
  .contact-title { font-size: var(--fs-md); font-weight: 700; color: var(--text); display: flex; align-items: center; gap: 8px; }
  .contact-sub { font-size: var(--fs-sm); color: var(--wp-green); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .header-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
  .mode-pill {
    background: var(--panel-bg); border: 1px solid var(--border);
    padding: 5px 11px; border-radius: var(--r-pill); font-size: var(--fs-sm);
    font-weight: 700; cursor: pointer; color: var(--wp-green);
  }
  /* Fondo sutil tipo WhatsApp Dark */
  .chat-messages {
    flex: 1; overflow-y: auto; padding: 18px 6%;
    display: flex; flex-direction: column; gap: 10px;
    background-image: radial-gradient(rgba(255,255,255,0.03) 1px, transparent 0);
    background-size: 22px 22px;
  }
  .msg { max-width: 78%; padding: 9px 13px 7px 13px; border-radius: var(--r-md); font-size: var(--fs-md); line-height: 1.5; position: relative; box-shadow: 0 1px 2px rgba(0,0,0,0.35); }
  .msg-user { align-self: flex-end; background: var(--bubble-out); color: #e9edef; border-top-right-radius: 2px; white-space: pre-wrap; }
  .msg-ai { align-self: flex-start; background: var(--bubble-in); color: #e9edef; border-top-left-radius: 2px; }
  .msg-ai h3 { color: var(--diamond); font-size: var(--fs-md); margin: 8px 0 5px 0; border-bottom: 1px solid rgba(83,189,235,0.2); padding-bottom: 3px; }
  .msg-ai h3:first-child { margin-top: 0; }
  .msg-ai strong { color: var(--wp-green-hover); font-weight: 700; }
  .msg-ai p { margin-bottom: 6px; }
  .step-card { background: rgba(11, 20, 26, 0.55); border-left: 3px solid var(--wp-green); padding: 7px 10px; margin: 5px 0; border-radius: 0 7px 7px 0; }
  .step-num { display: inline-block; background: var(--wp-green); color: var(--ink); font-weight: 800; font-size: var(--fs-xs); padding: 1px 6px; border-radius: var(--r-pill); margin-right: 6px; }
  .bullet-item { padding-left: 13px; position: relative; margin: 4px 0; }
  .bullet-item::before { content: "•"; color: var(--diamond); font-weight: bold; position: absolute; left: 2px; }
  .protip-box { background: rgba(245, 158, 11, 0.12); border-left: 3px solid var(--gold); padding: 7px 10px; border-radius: var(--r-sm); margin-top: 7px; color: #fef3c7; font-size: var(--fs-base); }
  .msg-meta { display: flex; justify-content: flex-end; align-items: center; gap: 5px; margin-top: 4px; font-size: var(--fs-xs); color: var(--muted); }
  .checks { color: var(--diamond); font-weight: 800; }
  /* Chips rápidos y Barra de entrada estilo WhatsApp */
  .quick-bar { padding: 7px 16px; display: flex; gap: 7px; overflow-x: auto; background: var(--panel-bg); border-top: 1px solid var(--border); }
  .chip { background: var(--rail-bg); border: 1px solid var(--border); color: var(--text); padding: 5px 11px; border-radius: var(--r-pill); font-size: var(--fs-sm); cursor: pointer; white-space: nowrap; }
  .chip:hover { border-color: var(--wp-green); color: var(--wp-green-hover); }
  .chat-footer {
    min-height: 62px; background: var(--panel-header);
    padding: 10px 16px; display: flex; align-items: center; gap: 10px;
  }
  .chat-footer input {
    flex: 1; background: var(--hover); border: none; color: var(--text);
    padding: 11px 16px; border-radius: 22px; font-size: var(--fs-md); outline: none;
  }
  .send-circle {
    width: 42px; height: 42px; border-radius: 50%; border: none;
    background: var(--wp-green); color: var(--ink); cursor: pointer;
    display: flex; align-items: center; justify-content: center; flex-shrink: 0;
  }
  .send-circle:hover { background: var(--wp-green-hover); }
  .send-circle svg { width: 20px; height: 20px; fill: currentColor; }
  /* Utilidades que sustituyen estilos inline repetidos */
  .row-gap { display: flex; gap: 6px; align-items: center; }
  .row-between { display: flex; justify-content: space-between; align-items: center; }
  .mb-6 { margin-bottom: 6px; }
  .mb-7 { margin-bottom: 7px; }
  .m-0 { margin: 0; }
  .stack-5 { display: flex; flex-direction: column; gap: 5px; }
  .label-muted { font-size: var(--fs-xs); color: var(--muted); font-weight: 600; margin-bottom: 6px; }
  .pill-cyan { font-size: var(--fs-xs); color: var(--diamond); background: rgba(83,189,235,0.12); padding: 1px 7px; border-radius: var(--r-pill); }
  .etapa-badge { background: var(--wp-green); color: var(--ink); font-weight: 800; font-size: var(--fs-xs); padding: 2px 8px; border-radius: var(--r-pill); }
  .etapa-titulo { font-weight: 700; color: var(--wp-green-hover); font-size: var(--fs-base); }
  .etapa-accion { font-size: var(--fs-base); color: var(--text); line-height: 1.4; margin-bottom: 8px; }
  .progress { background: var(--panel-bg); height: 5px; border-radius: var(--r-pill); overflow: hidden; margin-bottom: 8px; }
  .progress-bar { background: var(--wp-green); height: 100%; transition: width 0.3s ease; }
  /* Iconos SVG en botones */
  .ico { width: 16px; height: 16px; fill: currentColor; vertical-align: middle; flex-shrink: 0; }
  .btn-wp .ico { margin-right: 5px; }
  .avatar svg { width: 22px; height: 22px; fill: currentColor; }
  /* Estado "respondiendo" */
  .typing { display: inline-flex; gap: 4px; padding: 6px 2px; }
  .typing i { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); animation: typing-pulse 1.2s infinite ease-in-out; }
  .typing i:nth-child(2) { animation-delay: 0.15s; }
  .typing i:nth-child(3) { animation-delay: 0.3s; }
  @keyframes typing-pulse { 0%, 80%, 100% { opacity: 0.25; } 40% { opacity: 1; } }
  /* Foco visible para teclado */
  :focus-visible { outline: 2px solid var(--focus); outline-offset: 2px; }
  button:focus:not(:focus-visible), input:focus:not(:focus-visible) { outline: none; }
  .chat-footer input:focus-visible, .wp-search input:focus-visible { outline: 2px solid var(--wp-green); outline-offset: 0; }
  .mc-slot.clickable:focus-visible { outline: 2px solid var(--focus); outline-offset: 1px; transform: scale(1.04); z-index: 2; }
  /* Respeta a quien prefiere menos movimiento */
  @media (prefers-reduced-motion: reduce) {
    *, *::before, *::after { animation-duration: 0.01ms !important; animation-iteration-count: 1 !important; transition-duration: 0.01ms !important; scroll-behavior: auto !important; }
  }
  /* Diseño adaptable: panel lateral flotante en pantallas medianas y pequeñas */
  @media (max-width: 900px) {
    .wp-drawer { position: absolute; top: 0; bottom: 0; left: 60px; width: min(345px, calc(100vw - 60px)); min-width: 0; z-index: 25; box-shadow: 4px 0 18px rgba(0,0,0,0.45); }
    .wp-drawer.collapsed { width: 0; min-width: 0; }
  }
  @media (max-width: 560px) {
    .wp-rail { width: 52px; min-width: 52px; }
    .rail-btn { width: 38px; height: 38px; }
    .chat-header { padding: 0 12px; }
    .mode-pill { font-size: var(--fs-xs); padding: 4px 9px; }
    .chat-messages { padding: 12px 3%; }
    .msg { max-width: 92%; }
    .quick-bar { padding: 6px 10px; }
    .chat-footer { padding: 8px 10px; }
  }
  /* Encabezado del panel: el título se trunca en vez de chocar con los botones */
  .drawer-header { gap: 8px; }
  .drawer-header h2 { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .drawer-header > div { flex-shrink: 0; }
  /* Scrollbars discretos */
  ::-webkit-scrollbar { width: 6px; height: 6px; }
  ::-webkit-scrollbar-thumb { background: #374045; border-radius: var(--r-sm); }
/* Interruptor deslizante Online / Offline */
.net-switch-wrap {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: rgba(255,255,255,0.06);
  border: 1px solid rgba(255,255,255,0.12);
  border-radius: 999px;
  padding: 4px 10px 4px 6px;
  cursor: pointer;
  user-select: none;
  font-size: 12px;
  font-weight: 600;
  transition: border-color .2s, background .2s;
}
.net-switch-wrap:hover { border-color: rgba(255,255,255,0.28); }
.net-switch-track {
  position: relative;
  width: 34px;
  height: 18px;
  background: var(--wp-green, #00a884);
  border-radius: 999px;
  transition: background .25s;
}
.net-switch-thumb {
  position: absolute;
  top: 2px;
  left: 18px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0,0,0,.4);
  transition: left .25s;
}
.net-switch-wrap.is-offline .net-switch-track { background: #667781; }
.net-switch-wrap.is-offline .net-switch-thumb { left: 2px; }
.net-switch-label { color: #e9edef; white-space: nowrap; }
.offline-seed-box {
  background: rgba(0, 168, 132, 0.08);
  border: 1px solid rgba(0, 168, 132, 0.25);
  border-radius: 10px;
  padding: 10px;
  margin-bottom: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.offline-seed-row { display: flex; gap: 6px; align-items: center; }
.offline-seed-row input {
  flex: 1;
  min-width: 0;
  background: rgba(0,0,0,0.28);
  border: 1px solid rgba(255,255,255,0.14);
  border-radius: 6px;
  color: #e9edef;
  padding: 6px 8px;
  font-size: 12px;
}
.offline-struct-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px;
}
.offline-struct-grid button {
  width: 100%;
  text-align: left;
  padding: 6px 8px;
  font-size: 11.5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
</head>
<body>
  <!-- 1. Barra Vertical de Íconos estilo WhatsApp Web -->
  <nav class="wp-rail">
    <div class="rail-group">
      <!-- Chat / Alternar Panel -->
      <button class="rail-btn" id="rail-chat" title="Solo Chat (Ocultar panel lateral)" aria-label="Solo Chat (Ocultar panel lateral)" onclick="colapsarDrawer()">
        <svg viewBox="0 0 24 24"><path d="M20 2H4c-1.1 0-2 .9-2 2v18l4-4h14c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm-2 10H6v-2h12v2zm0-3H6V7h12v2z"/></svg>
      </button>
      <!-- Ruta e Inventario -->
      <button class="rail-btn active" id="rail-inv" title="Ruta Survival e Inventario" aria-label="Ruta Survival e Inventario" onclick="toggleVistaDrawer('inv')">
        <svg viewBox="0 0 24 24"><path d="M18 6h-2c0-2.21-1.79-4-4-4S8 3.79 8 6H6c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V8c0-1.1-.9-2-2-2zm-6-2c1.1 0 2 .9 2 2h-4c0-1.1.9-2 2-2zm6 16H6V8h2v2c0 .55.45 1 1 1s1-.45 1-1V8h4v2c0 .55.45 1 1 1s1-.45 1-1V8h2v12z"/></svg>
        <span class="rail-badge" id="badge-etapa">1/5</span>
      </button>
      <!-- Crafteo Visual -->
      <button class="rail-btn" id="rail-craft" title="Crafteo Visual (Mesa 3×3 / 2×2)" aria-label="Crafteo Visual (Mesa 3×3 / 2×2)" onclick="toggleVistaDrawer('craft')">
        <svg viewBox="0 0 24 24"><path d="M4 4h4v4H4V4zm6 0h4v4h-4V4zm6 0h4v4h-4V4zM4 10h4v4H4v-4zm6 0h4v4h-4v-4zm6 0h4v4h-4v-4zM4 16h4v4H4v-4zm6 0h4v4h-4v-4zm6 0h4v4h-4v-4z"/></svg>
        <span class="rail-dot" id="dot-craft" style="display:none;"></span>
      </button>
      <!-- Radar -->
      <button class="rail-btn" id="rail-radar" title="Radar de Estructuras y Biomas" aria-label="Radar de Estructuras y Biomas" onclick="toggleVistaDrawer('radar')">
        <svg viewBox="0 0 24 24"><path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm0 18c-4.41 0-8-3.59-8-8s3.59-8 8-8 8 3.59 8 8-3.59 8-8 8zm-5.5-2.5l7.51-3.49L17.5 6.5 9.99 9.99 6.5 17.5zm5.5-6.6c.61 0 1.1.49 1.1 1.1s-.49 1.1-1.1 1.1-1.1-.49-1.1-1.1.49-1.1 1.1-1.1z"/></svg>
        <span class="rail-dot"></span>
      </button>
    </div>
    <div class="rail-group">
      <div class="rail-divider"></div>
      <!-- Sincronización Tiempo Real -->
      <button class="rail-btn" id="rail-rt" title="Tiempo Real: ON (Clic para pausar/reanudar)" aria-label="Tiempo Real: ON (Clic para pausar/reanudar)" onclick="toggleTiempoReal()">
        <svg viewBox="0 0 24 24"><path d="M12 4V1L8 5l4 4V6c3.31 0 6 2.69 6 6 0 1.01-.25 1.97-.7 2.8l1.46 1.46C19.54 15.03 20 13.57 20 12c0-4.42-3.58-8-8-8zm0 14c-3.31 0-6-2.69-6-6 0-1.01.25-1.97.7-2.8L5.24 7.74C4.46 8.97 4 10.43 4 12c0 4.42 3.58 8 8 8v3l4-4-4-4v3z"/></svg>
        <span class="rail-dot" id="dot-rt"></span>
      </button>
    </div>
  </nav>
  <!-- 2. Panel Lateral Desplegable tipo WhatsApp -->
  <aside class="wp-drawer" id="wp-drawer">
    <div class="drawer-header">
      <h2 id="drawer-title">Ruta & Inventario</h2>
      <div class="row-gap">
        <button class="btn-wp" id="btn-scan" onclick="escanearCofres()"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>Escanear</button>
        <button class="btn-wp-ghost" title="Ocultar panel" aria-label="Ocultar panel" onclick="colapsarDrawer()"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M15.41 7.41 14 6l-6 6 6 6 1.41-1.41L10.83 12z"/></svg></button>
      </div>
    </div>
    <div class="drawer-body">
      <!-- Vista 1: Ruta Survival e Inventario -->
      <div class="drawer-view active" id="view-inv">
        <div class="wp-card">
          <div class="row-between mb-6">
            <span id="etapa-badge" class="etapa-badge">ETAPA 1/5</span>
            <span id="etapa-titulo" class="etapa-titulo">Cargando...</span>
          </div>
          <div class="progress">
            <div id="etapa-bar" class="progress-bar" style="width:20%;"></div>
          </div>
          <p id="etapa-accion" class="etapa-accion"></p>
          <div id="hud-alerts-grid" class="stack-5"></div>
        </div>
        <div class="wp-card">
          <h3>En tus bolsillos</h3>
          <div class="tags" id="inv-bolsillos"></div>
        </div>
        <div class="wp-card">
          <div class="row-between mb-7">
            <h3 class="m-0">Cofres y Ender</h3>
            <span id="estado-cofres" class="pill-cyan">0 cofres</span>
          </div>
          <div class="tags" id="inv-cofres"></div>
        </div>
      </div>
      <!-- Vista 2: Crafteo Visual estilo JEI (Just Enough Items) -->
      <div class="drawer-view" id="view-craft">
        <div class="wp-search">
          <button class="btn-wp-ghost" id="jei-back-btn" title="Volver al ítem anterior" aria-label="Volver al ítem anterior" onclick="jeiVolverAtras()" disabled><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20z"/></svg></button>
          <input type="text" id="input-receta" aria-label="Buscar bloque o ítem" placeholder="Buscar bloque o ítem (ej. horno, hierro, palo)..." oninput="filtrarCatalogoJEI()" onkeydown="if(event.key==='Enter') buscarRecetaManual()">
          <button class="btn-wp" onclick="buscarRecetaManual()">Buscar</button>
        </div>
        <div class="jei-toolbar">
          <div class="jei-item-head">
            <img id="jei-head-icon" src="/api/tex/crafting_table" onerror="this.style.display='none'">
            <span class="jei-item-title" id="jei-head-name">Mesa de trabajo</span>
          </div>
          <div class="jei-modes">
            <button class="jei-mode-btn active" id="jei-btn-r" title="Ver cómo fabricar o conseguir (R)" onclick="cambiarModoJEI('receta')">Receta (R)</button>
            <button class="jei-mode-btn" id="jei-btn-u" title="Ver qué se puede hacer con este bloque (U)" onclick="cambiarModoJEI('usos')">Usos (U)</button>
          </div>
        </div>
        <div id="craft-visual-container"></div>
        <div class="wp-card" id="craft-ing-list">
          <h3>Materiales / Detalles</h3>
          <div class="tags"></div>
        </div>
        <div>
          <p class="label-muted">Catálogo JEI · clic izq: receta · clic der: usos</p>
          <div class="jei-catalog-grid" id="jei-catalog-grid"></div>
        </div>
      </div>
      <!-- Vista 3: Radar -->
      <div class="drawer-view" id="view-radar">
        <div class="wp-search">
          <input type="text" id="input-bioma" aria-label="Buscar bioma" placeholder="Bioma (jungla, cerezo, mesa)..." onkeydown="if(event.key==='Enter') buscarBioma()">
          <button class="btn-wp" onclick="buscarBioma()">Buscar</button>
        </div>
        <div id="radar-output" class="radar-result" style="display:none;"></div>
        <div class="offline-seed-box" id="offline-seed-box" style="display:none;">
          <div style="font-size:12px;font-weight:600;color:var(--wp-green);">Semilla del mundo</div>
          <div class="offline-seed-row">
            <input type="text" id="input-seed-mundo" placeholder="Escribe la semilla del mundo..." />
            <button class="btn-wp" type="button" onclick="guardarSemillaMundo()">Guardar</button>
          </div>
        </div>
        <div class="radar-grid" id="radar-grid"></div>
      </div>
    </div>
  </aside>
  <!-- 3. Conversación Principal estilo WhatsApp -->
  <main class="wp-chat">
    <header class="chat-header">
      <div class="contact-info">
        <div class="avatar" aria-hidden="true"><svg viewBox="0 0 24 24"><path d="M12 2 3 9l9 13 9-13z"/></svg></div>
        <div class="contact-text">
          <div class="contact-title">
            <span>Minecraft AI Survival Coach</span>
            <span id="db-stats" class="label-muted">SQLite</span>
          </div>
          <div class="contact-sub" id="hud-status-line">en línea • X=0, Y=64, Z=0 • <span id="ui-fase-dia">☀️ Día</span> • ❤️ 20/20 • 🍖 20/20</div>
        </div>
      </div>
      <div class="header-actions">
        <button class="mode-pill" id="btn-modo-toggle" onclick="alternarModo()">Guía extrema</button>
        <div class="net-switch-wrap" id="switch-offline" role="switch" aria-checked="true" tabindex="0" title="Alternar conexi?n con Minecraft (Online / Offline)" onclick="alternarModoOffline()">
          <span class="net-switch-track"><span class="net-switch-thumb"></span></span>
          <span class="net-switch-label" id="lbl-offline">Online</span>
        </div>
      </div>
    </header>
    <div class="chat-messages" id="chat-box">
      <div class="msg msg-ai">
        <p><strong>¡Listo para jugar!</strong> Usa los íconos de la izquierda para abrir tu <strong>Inventario</strong>, la <strong>Mesa de Crafteo Visual</strong> o el <strong>Radar</strong>, o escríbeme aquí como en un chat.</p>
        <div class="msg-meta"><span>Coach IA</span> <span class="checks">✓✓</span></div>
      </div>
    </div>
    <div class="quick-bar">
      <button class="chip" onclick="enviarConsulta('¿Qué hago ahora mismo según mi etapa?')">¿Qué hago ahora?</button>
      <button class="chip" onclick="enviarConsulta('¿Qué puedo fabricar en mi Mesa de trabajo o fundir en el Horno con lo que tengo?')">Mesa y horno</button>
      <button class="chip" onclick="enviarConsulta('¿Cómo consigo Mending rápido con aldeanos?')">Conseguir Mending</button>
      <button class="chip" onclick="enviarConsulta('¿En qué capa Y debo minar diamantes y hierro?')">Capas de minería</button>
    </div>
    <footer class="chat-footer">
      <input type="text" id="input-chat" aria-label="Mensaje para el coach" placeholder="Escribe un mensaje al Coach..." onkeydown="if(event.key==='Enter') enviarConsulta()">
      <button class="send-circle" title="Enviar" aria-label="Enviar" onclick="enviarConsulta()">
        <svg viewBox="0 0 24 24"><path d="M2.01 21L23 12 2.01 3 2 10l15 2-15 2z"/></svg>
      </button>
    </footer>
  </main>
<script>
const ESTRUCTURAS = [
  ["1", "🏘️ Aldea"], ["3", "🔥 Fortaleza Nether"], ["4", "🗝️ Trial Chamber"],
  ["5", "🏺 Trail Ruins"], ["6", "👁️ Stronghold (End)"], ["7", "🌑 Ancient City"],
  ["8", "🟩 Slime Chunk"], ["9", "🏹 Pillager Outpost"], ["10", "🏚️ Mansión Bosque"],
  ["11", "💰 Tesoro Enterrado"], ["12", "🟣 Ruined Portal"], ["13", "🏜️ Templo Desierto"],
  ["14", "⛏️ Mineshaft"], ["15", "🔱 Monumento Oceánico"], ["16", "🌿 Templo Jungla"],
  ["17", "⛵ Barco Naufragado"], ["18", "🧪 Cabaña Bruja"], ["19", "❄️ Iglú"],
  ["20", "🐷 Bastión Piglin"], ["21", "🏙️ End City"]
];
let vistaActual = "inv";
let modoInvasivoActual = true;
let modoOfflineActual = true;
window.addEventListener("DOMContentLoaded", () => {
  aplicarUIModoOffline(modoOfflineActual);
});
function aplicarUIModoOffline(offline) {
  modoOfflineActual = !!offline;
  const sw = document.getElementById("switch-offline");
  const lbl = document.getElementById("lbl-offline");
  if (sw && lbl) {
    sw.classList.toggle("is-offline", modoOfflineActual);
    sw.setAttribute("aria-checked", String(!modoOfflineActual));
    lbl.textContent = modoOfflineActual ? "Offline" : "Online";
  }
  const seedBox = document.getElementById("offline-seed-box");
  if (seedBox) seedBox.style.display = modoOfflineActual ? "flex" : "none";
  const hud = document.getElementById("hud-status-line");
  if (modoOfflineActual && hud) {
    hud.textContent = "OFFLINE";
    hud.style.color = "#8696a0";
  }
}
async function alternarModoOffline() {
  const nuevoOffline = !modoOfflineActual;
  aplicarUIModoOffline(nuevoOffline);
  try {
    const ox = parseInt(document.getElementById("input-off-x")?.value || "0", 10) || 0;
    const oz = parseInt(document.getElementById("input-off-z")?.value || "0", 10) || 0;
    await fetchConTimeout("/api/modo", {
      method: "POST",
      body: JSON.stringify({ modo_offline: nuevoOffline, offline_x: ox, offline_z: oz })
    }, 5000);
    if (!nuevoOffline) {
      await actualizarTelemetria();
    }
  } catch (e) {}
}
async function guardarSemillaMundo() {
  const inp = document.getElementById("input-seed-mundo");
  if (!inp) return;
  const seed = inp.value.trim();
  const ox = parseInt(document.getElementById("input-off-x")?.value || "0", 10) || 0;
  const oz = parseInt(document.getElementById("input-off-z")?.value || "0", 10) || 0;
  try {
    const res = await fetchConTimeout("/api/seed", {
      method: "POST",
      body: JSON.stringify({ seed, offline_x: ox, offline_z: oz })
    }, 5000);
    const data = await res.json();
    agregarMensaje(data.mensaje || "? Semilla actualizada.", "ai");
  } catch (e) {
    agregarMensaje("? No se pudo guardar la semilla.", "ai");
  }
}
let tiempoRealActivo = true;
let ocupado = false;
const eventosDisparados = new Set();
let jeiEstado = {
  itemId: "crafting_table",
  itemNombre: "Mesa de trabajo",
  modo: "receta",
  entradas: [],
  indice: 0,
  historial: []
};
function toggleVistaDrawer(vista) {
  const drawer = document.getElementById("wp-drawer");
  const yaAbiertoMismaVista = !drawer.classList.contains("collapsed") && vistaActual === vista;
  if (yaAbiertoMismaVista) {
    colapsarDrawer();
    return;
  }
  abrirVistaDrawer(vista);
}
function abrirVistaDrawer(vista) {
  const drawer = document.getElementById("wp-drawer");
  vistaActual = vista;
  drawer.classList.remove("collapsed");
  ["chat", "inv", "craft", "radar"].forEach(v => {
    const btn = document.getElementById("rail-" + v);
    if (btn) btn.classList.toggle("active", v === vista);
  });
  ["inv", "craft", "radar"].forEach(v => {
    document.getElementById("view-" + v).classList.toggle("active", v === vista);
  });
  const titulos = {
    inv: "Ruta & Inventario",
    craft: "Crafteo Visual",
    radar: "Radar de Estructuras"
  };
  document.getElementById("drawer-title").textContent = titulos[vista] || "Panel";
  document.getElementById("btn-scan").style.display = (vista === "inv") ? "inline-block" : "none";
  const dotCraft = document.getElementById("dot-craft");
  if (vista === "craft" && dotCraft) dotCraft.style.display = "none";
}
function colapsarDrawer() {
  document.getElementById("wp-drawer").classList.add("collapsed");
  ["inv", "craft", "radar"].forEach(v => {
    const el = document.getElementById("rail-" + v);
    if (el) el.classList.remove("active");
  });
  const railChat = document.getElementById("rail-chat");
  if (railChat) railChat.classList.add("active");
}
function initRadar() {
  const grid = document.getElementById("radar-grid");
  if (!grid) return;
  grid.innerHTML = "";
  ESTRUCTURAS.forEach(([id, label]) => {
    const b = document.createElement("button");
    b.className = "radar-btn";
    b.textContent = label;
    b.onclick = () => ejecutarRadar(id, "");
    grid.appendChild(b);
  });
}
function renderTags(containerId, obj) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const entries = Object.entries(obj || {});
  if (!entries.length) {
    el.innerHTML = '<span style="color:var(--muted); font-size: var(--fs-sm);">Vacío / Sin registros</span>';
    return;
  }
  el.innerHTML = entries.map(([k, v]) => `<div class="tag">${k} <span>x${v}</span></div>`).join("");
}
function renderTagsInteractivos(containerId, listaItems, fallbackObj) {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (listaItems && listaItems.length) {
    el.innerHTML = listaItems.map(it =>
      `<div class="tag tag-clickable" role="button" tabindex="0" title="Clic izq: Cómo hacer | Clic der: Qué hacer con ${it.nombre}"
        onclick="abrirEnJEI('${it.id}', 'receta')"
        oncontextmenu="event.preventDefault(); abrirEnJEI('${it.id}', 'usos')">${it.nombre} <span>x${it.cantidad}</span></div>`
    ).join("");
    return;
  }
  renderTags(containerId, fallbackObj);
}
function iconoItemMC(id) {
  if (!id) return "";
  const k = id.toLowerCase();
  if (k.includes("planks")) return "🪵";
  if (k.includes("log") || k.includes("wood")) return "🌲";
  if (k === "stick") return "🥢";
  if (k.includes("cobblestone") || k === "stone" || k.includes("deepslate")) return "🪨";
  if (k.includes("iron")) return "⛓️";
  if (k.includes("gold")) return "🪙";
  if (k.includes("diamond")) return "💎";
  if (k.includes("netherite")) return "🖤";
  if (k.includes("coal")) return "⚫";
  if (k.includes("redstone")) return "🔴";
  if (k.includes("lapis")) return "🔵";
  if (k.includes("emerald")) return "💚";
  if (k.includes("pickaxe")) return "⛏️";
  if (k.includes("sword")) return "🗡️";
  if (k.includes("axe")) return "🪓";
  if (k.includes("shovel")) return "🥄";
  if (k.includes("shield")) return "🛡️";
  if (k.includes("bucket")) return "🪣";
  if (k.includes("furnace")) return "🔥";
  if (k.includes("crafting_table")) return "🧰";
  if (k.includes("chest")) return "📦";
  if (k.includes("bed")) return "🛏️";
  if (k.includes("wool")) return "🧶";
  if (k.includes("torch")) return "🕯️";
  if (k.includes("leather")) return "🟫";
  if (k.includes("paper") || k.includes("book")) return "📖";
  if (k.includes("obsidian")) return "🟪";
  if (k.includes("glass")) return "🪟";
  if (k.includes("string") || k.includes("bow")) return "🏹";
  return "📦";
}
function renderIconoMC(id) {
  if (!id) return "";
  const clean = id.replace("minecraft:", "").toLowerCase();
  const em = iconoItemMC(clean);
  return `<img class="mc-tex" src="/api/tex/${clean}" alt="${clean}" onerror="this.outerHTML='<span style=font-size:1.35rem>${em}</span>'">`;
}
async function fetchConTimeout(url, opciones = {}, ms = 45000) {
  const ctrl = new AbortController();
  const id = setTimeout(() => ctrl.abort(), ms);
  try {
    const res = await fetch(url, { ...opciones, signal: ctrl.signal });
    clearTimeout(id);
    return res;
  } catch (e) {
    clearTimeout(id);
    throw e;
  }
}
async function abrirEnJEI(itemId, modo = "receta", query = "", guardarHistorial = true) {
  if (guardarHistorial && jeiEstado.itemId && (jeiEstado.itemId !== itemId || jeiEstado.modo !== modo)) {
    jeiEstado.historial.push({ itemId: jeiEstado.itemId, modo: jeiEstado.modo });
    if (jeiEstado.historial.length > 15) jeiEstado.historial.shift();
  }
  const backBtn = document.getElementById("jei-back-btn");
  if (backBtn) backBtn.disabled = jeiEstado.historial.length === 0;
  try {
    const res = await fetchConTimeout("/api/jei", {
      method: "POST",
      body: JSON.stringify({ item_id: itemId, query: query, modo: modo })
    }, 8000);
    const data = await res.json();
    jeiEstado.itemId = data.item_id;
    jeiEstado.itemNombre = data.item_nombre;
    jeiEstado.modo = data.modo;
    jeiEstado.entradas = data.entradas || [];
    jeiEstado.indice = 0;
    if (itemId || query) abrirVistaDrawer("craft");
    actualizarCabeceraJEI();
    renderizarEntradaActualJEI();
    renderizarCatalogoJEI(data.catalogo || []);
    if (modo === "usos" && data.item_nombre && !ocupado) {
      const listaCraftUsos = (data.entradas || [])
        .map(e => e.nombre_resultado)
        .filter(Boolean)
        .slice(0, 8)
        .join(", ");
      const contextoExtra = listaCraftUsos
        ? `En crafteo/horno se usa para hacer: ${listaCraftUsos}.`
        : "No es ingrediente directo de crafteo (o es un bloque funcional, herramienta, comida o recurso).";
      enviarConsulta(
        `Explícame primero y al detalle para qué sirve "${data.item_nombre}" en Minecraft (mecánicas, encantamientos, redstone, pociones o utilidad) y qué puedo fabricar con él. (${contextoExtra})`
      );
    }
  } catch (e) {}
}
function jeiVolverAtras() {
  if (!jeiEstado.historial.length) return;
  const prev = jeiEstado.historial.pop();
  abrirEnJEI(prev.itemId, prev.modo, "", false);
}
function cambiarModoJEI(nuevoModo) {
  abrirEnJEI(jeiEstado.itemId, nuevoModo, "", true);
}
function moverPaginaJEI(delta) {
  const total = jeiEstado.entradas.length;
  if (total <= 1) return;
  jeiEstado.indice = (jeiEstado.indice + delta + total) % total;
  renderizarEntradaActualJEI();
}
function actualizarCabeceraJEI() {
  const img = document.getElementById("jei-head-icon");
  if (img) {
    img.style.display = "inline-block";
    img.src = `/api/tex/${jeiEstado.itemId}`;
  }
  const headName = document.getElementById("jei-head-name");
  if (headName) headName.textContent = jeiEstado.itemNombre;
  const btnR = document.getElementById("jei-btn-r");
  const btnU = document.getElementById("jei-btn-u");
  if (btnR) btnR.classList.toggle("active", jeiEstado.modo === "receta");
  if (btnU) btnU.classList.toggle("active", jeiEstado.modo === "usos");
}
function renderizarEntradaActualJEI() {
  const cont = document.getElementById("craft-visual-container");
  const ingBox = document.getElementById("craft-ing-list");
  if (!cont || !ingBox) return;
  const total = jeiEstado.entradas.length;
  if (!total) {
    cont.innerHTML = `
      <div class="wp-card" style="text-align:center;">
        <p style="color:var(--text); font-size: var(--fs-base); margin-bottom:8px;">
          <strong>${jeiEstado.itemNombre}</strong> ${jeiEstado.modo === "usos" ? "no se usa como ingrediente en la mesa de crafteo, pero tiene utilidad funcional en el juego." : "no tiene receta de crafteo directo."}
        </p>
        <button class="btn-wp" onclick="enviarConsulta('¿Para qué sirve ${jeiEstado.itemNombre} en Minecraft y cómo lo aprovecho?')">🤖 Explicar utilidad con IA</button>
      </div>`;
    ingBox.innerHTML = `<h3>Utilidad en el Juego</h3><p style="font-size: var(--fs-base); color:var(--muted);">El Coach IA te explica su función directamente en el chat.</p>`;
    return;
  }
  const rec = jeiEstado.entradas[jeiEstado.indice];
  const pagerHtml = total > 1 ? `
    <div class="jei-pager">
      <button onclick="moverPaginaJEI(-1)">◀</button>
      <span>${jeiEstado.modo === "usos" ? "Uso" : "Receta"} ${jeiEstado.indice + 1} de ${total}</span>
      <button onclick="moverPaginaJEI(1)">▶</button>
    </div>` : "";
  if (rec.tipo === "horno") {
    cont.innerHTML = `
      <div class="mc-bench">
        ${pagerHtml}
        <div class="mc-bench-title">
          <span>${rec.nombre_resultado}</span>
          <span style="font-size: var(--fs-xs); background:#b45309; color:#fff; padding:2px 6px; border-radius: var(--r-sm);">🔥 ${rec.donde}</span>
        </div>
        <div class="mc-bench-area">
          <div class="furnace-col">
            <div class="mc-slot clickable" role="button" tabindex="0" title="Clic: Cómo conseguir ${rec.nombre_entrada}"
              onclick="abrirEnJEI('${rec.id_entrada}', 'receta')"
              oncontextmenu="event.preventDefault(); abrirEnJEI('${rec.id_entrada}', 'usos')">
              ${renderIconoMC(rec.id_entrada)}
              <span class="mc-slot-label">${rec.nombre_entrada}</span>
            </div>
            <div class="furnace-flame">🔥</div>
            <div class="mc-slot clickable" role="button" tabindex="0" title="Combustible: Carbón o Madera" onclick="abrirEnJEI('coal', 'receta')">
              ${renderIconoMC('coal')}
              <span class="mc-slot-label">Carbón</span>
            </div>
          </div>
          <div class="mc-arrow">➔</div>
          <div class="mc-slot mc-slot-result clickable" role="button" tabindex="0" title="${rec.nombre_resultado}"
            onclick="abrirEnJEI('${rec.id_resultado}', 'receta')"
            oncontextmenu="event.preventDefault(); abrirEnJEI('${rec.id_resultado}', 'usos')">
            ${renderIconoMC(rec.id_resultado)}
            <span class="mc-slot-label">${rec.nombre_resultado}</span>
            <span class="mc-count">${rec.cantidad}</span>
          </div>
        </div>
      </div>`;
    ingBox.innerHTML = `<h3>Proceso de Fundición</h3><p style="font-size: var(--fs-base); line-height:1.4;">${rec.descripcion}</p>`;
    return;
  }
  if (rec.tipo === "recoleccion") {
    const btnHorno = rec.funde_a
      ? `<div style="margin-top:8px;"><button class="btn-wp" onclick="abrirEnJEI('${rec.funde_a}', 'receta')">🔥 Fundir en Horno ➔ ${rec.funde_nombre}</button></div>`
      : "";
    cont.innerHTML = `
      <div class="mc-bench">
        <div class="mc-bench-title">
          <span>${rec.nombre_resultado}</span>
          <span style="font-size: var(--fs-xs); background:#047857; color:#fff; padding:2px 6px; border-radius: var(--r-sm);">⛏️ ${rec.donde}</span>
        </div>
        <div class="mc-bench-area">
          <div class="mc-slot mc-slot-result">${renderIconoMC(rec.id_resultado)}<span class="mc-slot-label">${rec.nombre_resultado}</span></div>
        </div>
      </div>`;
    ingBox.innerHTML = `<h3>Cómo Conseguirlo</h3><p style="font-size: var(--fs-base); line-height:1.4;">${rec.descripcion}</p>${btnHorno}`;
    return;
  }
  const cols = rec.tam_grid || 3;
  let slotsHtml = "";
  for (const fila of rec.grid) {
    for (const celda of fila) {
      if (!celda.id) {
        slotsHtml += `<div class="mc-slot"></div>`;
      } else {
        slotsHtml += `<div class="mc-slot clickable" role="button" tabindex="0" title="Clic izq: Cómo hacer ${celda.nombre} | Clic der: Usos"
          onclick="abrirEnJEI('${celda.id}', 'receta')"
          oncontextmenu="event.preventDefault(); abrirEnJEI('${celda.id}', 'usos')">
          ${renderIconoMC(celda.id)}<span class="mc-slot-label">${celda.nombre}</span>
        </div>`;
      }
    }
  }
  cont.innerHTML = `
    <div class="mc-bench">
      ${pagerHtml}
      <div class="mc-bench-title">
        <span>${rec.nombre_resultado}</span>
        <span style="font-size: var(--fs-xs); background:#373737; color:#fff; padding:2px 6px; border-radius: var(--r-sm);">${rec.donde}</span>
      </div>
      <div class="mc-bench-area">
        <div class="mc-grid" style="grid-template-columns: repeat(${cols}, 52px);">${slotsHtml}</div>
        <div class="mc-arrow">➔</div>
        <div class="mc-slot mc-slot-result clickable" role="button" tabindex="0" title="Clic izq: Receta | Clic der: Usos de ${rec.nombre_resultado}"
          onclick="abrirEnJEI('${rec.id_resultado}', 'receta')"
          oncontextmenu="event.preventDefault(); abrirEnJEI('${rec.id_resultado}', 'usos')">
          ${renderIconoMC(rec.id_resultado)}
          <span class="mc-slot-label">${rec.nombre_resultado}</span>
          <span class="mc-count">${rec.cantidad}</span>
        </div>
      </div>
    </div>`;
  const tags = (rec.ingredientes || []).map(i =>
    `<div class="tag tag-clickable" role="button" tabindex="0" title="Clic para ver cómo hacer ${i.nombre}"
      onclick="abrirEnJEI('${i.id}', 'receta')"
      oncontextmenu="event.preventDefault(); abrirEnJEI('${i.id}', 'usos')">${i.nombre} <span>x${i.cantidad}</span></div>`
  ).join("");
  ingBox.innerHTML = `<h3>Materiales necesarios (clic para inspeccionar)</h3><div class="tags">${tags || '<span class="muted">Sin datos</span>'}</div>`;
}
function renderizarCatalogoJEI(lista) {
  const grid = document.getElementById("jei-catalog-grid");
  if (!grid || !lista || !lista.length) return;
  grid.innerHTML = lista.map(it =>
    `<div class="jei-cat-cell" role="button" tabindex="0" title="${it.nombre} (Clic izq: Receta · Clic der: Usos)"
      onclick="abrirEnJEI('${it.id}', 'receta')"
      oncontextmenu="event.preventDefault(); abrirEnJEI('${it.id}', 'usos')">
      <img src="/api/tex/${it.id}" alt="${it.nombre}" onerror="this.outerHTML='<span style=font-size:1rem>${iconoItemMC(it.id)}</span>'">
    </div>`
  ).join("");
}
let _timerFiltroJEI = null;
function filtrarCatalogoJEI() {
  clearTimeout(_timerFiltroJEI);
  _timerFiltroJEI = setTimeout(() => {
    const q = document.getElementById("input-receta").value.trim();
    abrirEnJEI("", "receta", q, false);
  }, 300);
}
function buscarRecetaManual() {
  const q = document.getElementById("input-receta").value.trim();
  if (q) abrirEnJEI("", "receta", q, true);
}
function renderizarRecetaVisual(rec) {
  if (rec && rec.id_resultado) {
    abrirEnJEI(rec.id_resultado, "receta", "", true);
  }
}
async function actualizarTelemetria() {
  try {
    const res = await fetchConTimeout("/api/telemetria", {}, 5000);
    const data = await res.json();
    const t = data.telemetria;
    const fase = t.fase_dia || "\u2600\ufe0f D\u00eda";
    
    if (typeof data.modo_offline === "boolean" && data.modo_offline !== modoOfflineActual) {
      aplicarUIModoOffline(data.modo_offline);
    }
    const inpSeed = document.getElementById("input-seed-mundo");
    if (inpSeed && data.seed && data.seed.toLowerCase() !== "toy") {
      inpSeed.value = data.seed;
    }
    document.getElementById("db-stats").textContent = `${data.idioma_juego || "Español (México)"}`;
    document.getElementById("hud-status-line").textContent =
      (data.modo_offline || modoOfflineActual) ? "OFFLINE" : (`en línea • X=${t.x}, Y=${t.y}, Z=${t.z} • ${fase} • ❤️ ${t.vida} • 🍖 ${t.hambre}`);
    document.getElementById("hud-status-line").style.color = t.es_noche ? "var(--red)" : "var(--wp-green)";
    document.getElementById("estado-cofres").textContent = t.estado_cofres || "0 cofres";
    renderTagsInteractivos("inv-bolsillos", t.inv_bolsillos_jei, t.inv_bolsillos);
    renderTagsInteractivos("inv-cofres", t.inv_cofres_jei, t.inv_cofres);
    if (data.ruta_obj) {
      const r = data.ruta_obj;
      document.getElementById("badge-etapa").textContent = `${r.num_etapa}/5`;
      document.getElementById("etapa-badge").textContent = `ETAPA ${r.num_etapa}/5`;
      document.getElementById("etapa-titulo").textContent = r.titulo_etapa;
      document.getElementById("etapa-bar").style.width = `${r.num_etapa * 20}%`;
      document.getElementById("etapa-accion").textContent = r.accion_corta;
      const pills = [];
      if (r.aldea) {
        pills.push(`<div style="background:rgba(83,189,235,0.12); border:1px solid rgba(83,189,235,0.3); padding:6px 8px; border-radius: var(--r-sm); font-size: var(--fs-sm);"><strong>Aldea:</strong> X=${r.aldea.x}, Z=${r.aldea.z} (${r.aldea.dist}m ${r.aldea.rumbo})</div>`);
      }
      pills.push(`<div style="display:flex; gap:6px;">
        <div style="flex:1; background:var(--panel-bg); border:1px solid var(--border); padding:5px 7px; border-radius: var(--r-sm); font-size: var(--fs-sm);">Comida: <strong style="color:${r.comida < 5 ? 'var(--red)' : 'var(--wp-green-hover)'}">${r.comida} uds</strong></div>
        <div style="flex:1; background:var(--panel-bg); border:1px solid var(--border); padding:5px 7px; border-radius: var(--r-sm); font-size: var(--fs-sm);">Cama: <strong style="color:${r.tiene_cama ? 'var(--wp-green-hover)' : 'var(--gold)'}">${r.tiene_cama ? 'Lista' : 'Falta'}</strong></div>
      </div>`);
      document.getElementById("hud-alerts-grid").innerHTML = pills.join("");
    }
    verificarEventosProactivos(data);
  } catch (e) {
    document.getElementById("hud-status-line").textContent = (data.modo_offline || modoOfflineActual) ? "OFFLINE" : ("desconectado del servidor Python...");
    document.getElementById("hud-status-line").style.color = "var(--red)";
  }
}
function toggleTiempoReal() {
  tiempoRealActivo = !tiempoRealActivo;
  document.getElementById("dot-rt").style.background = tiempoRealActivo ? "var(--wp-green)" : "var(--muted)";
}
async function alternarModo() {
  modoInvasivoActual = !modoInvasivoActual;
  const btn = document.getElementById("btn-modo-toggle");
  btn.textContent = modoInvasivoActual ? "Guía extrema" : "🤫 Copiloto Discreto";
  btn.style.color = modoInvasivoActual ? "var(--wp-green)" : "var(--diamond)";
  try {
    await fetchConTimeout("/api/modo", { method: "POST", body: JSON.stringify({ modo_invasivo: modoInvasivoActual }) }, 5000);
    actualizarTelemetria();
  } catch (e) {}
}
async function escanearCofres() {
  if (ocupado) return;
  ocupado = true;
  const btn = document.getElementById("btn-scan");
  btn.textContent = "⏳...";
  try {
    const res = await fetchConTimeout("/api/escanear", { method: "POST" }, 15000);
    const data = await res.json();
    agregarMensaje("✅ " + data.mensaje, "ai");
    await actualizarTelemetria();
  } catch (e) {
    agregarMensaje("❌ No se pudieron escanear los cofres.", "ai");
  } finally {
    btn.textContent = "🔍 Escanear";
    ocupado = false;
  }
}
function formatearMarkdownPro(texto) {
  let html = texto.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/\*(.+?)\*/g, "<em>$1</em>");
  const lineas = html.split("\n");
  const salida = [];
  for (let linea of lineas) {
    let l = linea.trim();
    if (!l) continue;
    if (l.startsWith("### ") || l.startsWith("## ")) {
      salida.push(`<h3>${l.replace(/^#{2,3}\s+/, "")}</h3>`);
    } else if (/^\d+\.\s+/.test(l)) {
      const m = l.match(/^(\d+)\.\s+(.*)$/);
      salida.push(`<div class="step-card"><span class="step-num">${m[1]}</span>${m[2]}</div>`);
    } else if (l.startsWith("- ") || l.startsWith("• ")) {
      salida.push(`<div class="bullet-item">${l.slice(2)}</div>`);
    } else if (l.includes("💡") || l.toLowerCase().includes("pro-tip")) {
      salida.push(`<div class="protip-box">${l}</div>`);
    } else {
      salida.push(`<p>${l}</p>`);
    }
  }
  return salida.join("");
}
function horaActual() {
  return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
function agregarMensaje(texto, tipo, meta = "", recetaVis = null) {
  const box = document.getElementById("chat-box");
  const div = document.createElement("div");
  div.className = "msg " + (tipo === "user" ? "msg-user" : "msg-ai");
  if (tipo === "user") {
    div.textContent = texto;
    div.innerHTML += `<div class="msg-meta"><span>${horaActual()}</span> <span class="checks">✓✓</span></div>`;
  } else {
    div.innerHTML = formatearMarkdownPro(texto);
    if (recetaVis && recetaVis.id_resultado) {
      div.innerHTML += `<div style="margin-top:8px;"><button class="btn-wp" onclick="abrirEnJEI('${recetaVis.id_resultado}', 'receta')">⚒️ Ver en Crafteo Visual: ${recetaVis.nombre_resultado}</button></div>`;
    }
    div.innerHTML += `<div class="msg-meta"><span>${meta || horaActual()}</span> <span class="checks">✓✓</span></div>`;
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}
async function enviarConsulta(textoForzado = null, radarInfo = "") {
  if (ocupado) return;
  const input = document.getElementById("input-chat");
  const pregunta = textoForzado || input.value.trim();
  if (!pregunta) return;
  if (!textoForzado) input.value = "";
  ocupado = true;
  agregarMensaje(pregunta, "user");
  const loading = agregarMensaje("", "ai");
  loading.innerHTML = '<span class="typing" role="status" aria-label="El coach está respondiendo"><i></i><i></i><i></i></span>';
  try {
    const res = await fetchConTimeout("/api/chat", {
      method: "POST",
      body: JSON.stringify({ pregunta, radar_info: radarInfo })
    }, 180000);
    const data = await res.json();
    if (!res.ok) throw Object.assign(new Error(data.error || "Error del servidor"), { servidor: true });
    loading.remove();
    agregarMensaje(data.respuesta, "ai", `${data.tiempo}s • ${data.auditoria}`, data.receta_visual);
    if (data.receta_visual && jeiEstado.modo !== "usos") renderizarRecetaVisual(data.receta_visual);
    await actualizarTelemetria();
  } catch (e) {
    loading.textContent = e.servidor ? e.message : "No hay conexión con el servidor. Revisa que web_coach.py siga en ejecución y vuelve a intentarlo.";
  } finally {
    ocupado = false;
  }
}
async function verificarEventosProactivos(data) {
  if (!data.modo_invasivo || ocupado) return;
  const tel = data.telemetria;
  const ruta = data.ruta || "";
  if (tel.es_noche && !eventosDisparados.has("noche_activa")) {
    eventosDisparados.add("noche_activa");
    await lanzarGuiaProactiva(
      "🚨 ALERTA AUTOMÁTICA: Está anocheciendo o ya es de noche. Dame indicaciones inmediatas y paso a paso de dónde refugiarme (si hay aldea cerca o cómo hacer un refugio seguro ahora mismo) según mi inventario actual."
    );
    return;
  } else if (!tel.es_noche && eventosDisparados.has("noche_activa")) {
    eventosDisparados.delete("noche_activa");
  }
  const mEtapa = ruta.match(/ETAPA\s+(\d+)/);
  if (mEtapa) {
    const claveEtapa = "etapa_" + mEtapa[1];
    if (!eventosDisparados.has(claveEtapa)) {
      eventosDisparados.add(claveEtapa);
      await lanzarGuiaProactiva(
        `🧭 GUÍA PROACTIVA AUTOMÁTICA: Acabo de entrar a la ${mEtapa[0]}. Explícame sin que te lo pida qué debo hacer ahora mismo, qué craftear y hacia dónde ir.`
      );
    }
  }
}
async function lanzarGuiaProactiva(promptInterno) {
  if (ocupado) return;
  ocupado = true;
  const loading = agregarMensaje("🚨 Detecté un cambio en tu partida, preparando guía...", "ai");
  try {
    const res = await fetchConTimeout("/api/chat", {
      method: "POST",
      body: JSON.stringify({ pregunta: promptInterno, radar_info: "" })
    }, 180000);
    const data = await res.json();
    if (!res.ok) throw Object.assign(new Error(data.error || "Error del servidor"), { servidor: true });
    loading.remove();
    agregarMensaje(data.respuesta, "ai", `Proactivo • ${data.tiempo}s • ${data.auditoria}`, data.receta_visual);
    if (data.receta_visual) renderizarRecetaVisual(data.receta_visual);
  } catch (e) {
    loading.remove();
  } finally {
    ocupado = false;
  }
}
function buscarBioma() {
  const b = document.getElementById("input-bioma").value.trim();
  if (b) ejecutarRadar("2", b);
}
async function ejecutarRadar(opcion, bioma) {
  if (ocupado) return;
  ocupado = true;
  const out = document.getElementById("radar-output");
  out.style.display = "block";
  out.textContent = "🔎 Escaneando coordenadas...";
  try {
    const res = await fetchConTimeout("/api/radar", {
      method: "POST",
      body: JSON.stringify({ opcion, bioma , estructura: opcion, offline_x: parseInt(document.getElementById("input-off-x")?.value || "0", 10) || 0, offline_z: parseInt(document.getElementById("input-off-z")?.value || "0", 10) || 0 })
    }, 15000);
    const data = await res.json();
    out.textContent = "📍 " + data.resultado;
    ocupado = false;
    if (!data.resultado.includes("Can't find") && !data.resultado.includes("Could not find")) {
      enviarConsulta(`Ubicación encontrada: ${data.resultado}. ¿Cómo llego y qué debo llevar?`, data.resultado);
    }
  } catch (e) {
    out.textContent = "❌ Error al consultar el Radar.";
    ocupado = false;
  }
}
setInterval(() => {
  if (tiempoRealActivo && !ocupado && !modoOfflineActual) actualizarTelemetria();
}, 3000);
initRadar();
abrirEnJEI("crafting_table", "receta", "", false);
actualizarTelemetria();
document.addEventListener("keydown", (e) => {
  const el = e.target;
  if ((e.key === "Enter" || e.key === " ") && el.getAttribute && el.getAttribute("role") === "button") {
    e.preventDefault();
    el.click();
  }
});
// En pantallas pequeñas el panel empieza cerrado para que el chat sea visible
if (window.matchMedia("(max-width: 900px)").matches) {
  document.getElementById("wp-drawer").classList.add("collapsed");
}
</script>
</body>
</html>
"""
MAPA_ESTRUCTURAS_CHAT_OFFLINE = [
    (("naufragio", "barco hundido", "shipwreck"), "shipwreck"),
    (("end city", "ciudad del end", "shulker", "elitros", "elytra"), "end_city"),
    (("trail ruins", "ruinas de sendero", "arqueologia", "arqueolog?a"), "trail_ruins"),
    (("tesoro enterrado", "tesoro", "buried treasure", "corazon del mar", "coraz?n del mar"), "buried_treasure"),
    (("stronghold", "portal del end", "portal end", "end portal"), "stronghold"),
    (("slime", "slime chunk", "slimes"), "slime_chunk"),
    (("ancient city", "ciudad antigua", "deep dark", "warden"), "ancient_city"),
    (("trial chamber", "trial chambers", "camara de pruebas", "c?mara de pruebas"), "trial_chambers"),
    (("fortress", "fortaleza", "blaze", "wither"), "fortress"),
    (("bastion", "basti?n", "piglin"), "bastion_remnant"),
    (("aldea", "aldeano", "aldeanos", "village"), "village"),
    (("templo del desierto", "piramide", "pir?mide", "desert pyramid"), "desert_pyramid"),
    (("templo de la jungla", "jungle temple"), "jungle_temple"),
    (("bruja", "caba?a de bruja", "swamp hut"), "swamp_hut"),
    (("iglu", "igl?", "igloo"), "igloo"),
    (("monumento", "guardianes", "monument"), "monument"),
    (("mansion", "mansi?n", "evocador"), "mansion"),
    (("portal en ruinas", "ruined portal"), "ruined_portal"),
]
def _extraer_coords_texto(texto: str, def_x: int, def_z: int) -> tuple[int, int]:
    m_xz = re.search(r"x\s*[:=]?\s*(-?\d+).*?z\s*[:=]?\s*(-?\d+)", texto, re.IGNORECASE)
    if m_xz:
        return int(m_xz.group(1)), int(m_xz.group(2))
    m_par = re.search(r"\(\s*(-?\d+)\s*,\s*(-?\d+)\s*\)", texto)
    if m_par:
        return int(m_par.group(1)), int(m_par.group(2))
    return def_x, def_z
def procesar_intencion_offline_chat(mensaje: str) -> str | None:
    """Intercepta semillas y consultas de estructuras en modo Offline antes de invocar al LLM."""
    txt = mensaje.strip()
    low = txt.lower()
    # A. Detectar si el usuario esta entregando su semilla en el chat
    m_seed = re.search(
        r"(?:mi\s+)?(?:semilla|seed)(?:\s+(?:del\s+mundo|es))?\s*[:=]?\s*(-?\d{4,25}|[a-zA-Z0-9_.-]{3,32})",
        txt,
        re.IGNORECASE,
    )
    solo_numero_seed = re.fullmatch(r"-?\d{6,25}", txt)
    if m_seed or solo_numero_seed:
        semilla_raw = m_seed.group(1) if m_seed else solo_numero_seed.group(0)
        guardada = core.guardar_semilla_sql(semilla_raw)
        if guardada:
            return (
                f"?? **Semilla guardada en SQLite:** `{guardada}`.\n\n"
                "Ya puedes preguntarme d?nde queda cualquier **Stronghold**, **Aldea**, **Fortaleza**, "
                "**Basti?n**, **Ancient City**, **Trial Chambers** o **Slime Chunk** (puedes incluir tus coordenadas `X, Z` en la pregunta)."
            )
    # B. Detectar si pregunta ubicacion de alguna estructura soportada por Chunk Base Offline
    pide_ubicacion = any(
        w in low for w in ("donde", "d?nde", "ubicacion", "ubicaci?n", "coordenada", "buscar", "encuentro", "queda", "cerca", "chunk", "seed", "semilla")
    )
    estructura_detectada = None
    for aliases, clave in MAPA_ESTRUCTURAS_CHAT_OFFLINE:
        if any(a in low for a in aliases):
            estructura_detectada = clave
            break
    if estructura_detectada and (pide_ubicacion or estructura_detectada in ("stronghold", "slime_chunk")):
        semilla = core.obtener_semilla_sql()
        if not semilla:
            return (
                "?? **Necesito la semilla de tu mundo** para calcular esa ubicaci?n en **Modo Offline**.\n\n"
                "Escr?bela aqu? mismo (por ejemplo: `mi semilla es -4829104812`) o gu?rdala en el panel **Radar** de la izquierda."
            )
        ox, oz = _extraer_coords_texto(
            txt,
            int(ESTADO_APP.get("offline_x", 0) or 0),
            int(ESTADO_APP.get("offline_z", 0) or 0),
        )
        ESTADO_APP["offline_x"], ESTADO_APP["offline_z"] = ox, oz
        res_cb = core.buscar_estructura_offline(semilla, estructura_detectada, ox, oz)
        return (
            f"{res_cb}\n\n"
            f"*(C?lculo realizado offline desde `X={ox}, Z={oz}`. Si est?s en otra posici?n, dime por ejemplo: `d?nde queda el stronghold desde X=500 Z=-300`)*."
        )
    return None
class CoachHTTPHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass
    def _enviar_json(self, payload: dict, status: int = 200):
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            log.debug("Cliente HTTP cerro la conexion antes de recibir la respuesta.")
    def do_GET(self):
        if self.path == "/":
            raw = HTML_DASHBOARD.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif self.path.startswith("/api/tex/"):
            item_id = self.path.split("/api/tex/", 1)[1].split("?")[0]
            png = obtener_png_textura(item_id)
            if png:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
            else:
                self.send_error(404)
        elif self.path == "/api/telemetria":
            with LOCK_ESTADO:
                if ESTADO_APP.get("modo_offline"):
                    tel = {
                        "x": ESTADO_APP.get("offline_x", 0),
                        "y": 64,
                        "z": ESTADO_APP.get("offline_z", 0),
                        "vida": "Offline",
                        "hambre": "Offline",
                        "hora_ticks": 6000,
                        "es_noche": False,
                        "fase_dia": "Modo Offline",
                        "inv_bolsillos": {},
                        "inv_ender": {},
                        "inv_cofres": {},
                        "inv_total": {},
                        "estado_cofres": "BD local (Offline)",
                        "online": False,
                    }
                else:
                    tel = core.obtener_telemetria_completa()
                    if not core.obtener_semilla_sql():
                        try:
                            s_raw = core.enviar_rcon("seed")
                            m_s = re.search(r"\[(-?\d+)\]", str(s_raw))
                            if m_s:
                                core.guardar_semilla_sql(m_s.group(1))
                        except Exception:
                            pass
                ruta = core.evaluar_ruta_principiante(tel, ESTADO_APP["modo_invasivo"])
                stats = core.resumen_estadisticas_sql()
                semilla_actual = core.obtener_semilla_sql()
            tel_ui = dict(tel)
            tel_ui["inv_bolsillos"] = traducir_inventario_dict(tel.get("inv_bolsillos"))
            tel_ui["inv_cofres"] = traducir_inventario_dict(tel.get("inv_cofres"))
            tel_ui["inv_bolsillos_jei"] = [{"id": k, "nombre": traducir_item_es(k), "cantidad": v} for k, v in (tel.get("inv_bolsillos") or {}).items()]
            tel_ui["inv_cofres_jei"] = [{"id": k, "nombre": traducir_item_es(k), "cantidad": v} for k, v in (tel.get("inv_cofres") or {}).items()]
            self._enviar_json({
                "telemetria": tel_ui,
                "ruta": ruta,
                "ruta_obj": core.obtener_estado_ruta_estructurado(tel, ESTADO_APP["modo_invasivo"]),
                "db_stats": stats,
                "modo_invasivo": ESTADO_APP["modo_invasivo"],
                "modo_offline": ESTADO_APP.get("modo_offline", False),
                "seed": semilla_actual,
                "idioma_nombre": _IDIOMA_ACTIVO_CODE,
            })
        else:
            self.send_error(404)
    def _leer_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            raise ValueError("Content-Length inválido")
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError("Cuerpo de la petición demasiado grande")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("El cuerpo de la petición no es JSON válido")
        if not isinstance(data, dict):
            raise ValueError("Se esperaba un objeto JSON")
        return data
    def _enviar_error(self, status: int, mensaje: str):
        try:
            self._enviar_json({"error": mensaje}, status)
        except Exception as e:
            log.debug("No se pudo enviar el error al cliente: %s", e)
    def do_POST(self):
        try:
            body = self._leer_json()
        except ValueError as e:
            self._enviar_error(400, str(e))
            return
        try:
            self._despachar(body)
        except Exception as e:
            log.warning("Error silenciado en do_POST: %s", e)
            log.exception("Error procesando %s", self.path)
            self._enviar_error(500, "Error interno del coach. Revisa la consola de Python para ver el detalle.")
    def _despachar(self, body: dict):
        if self.path == "/api/modo":
            if "modo_invasivo" in body:
                ESTADO_APP["modo_invasivo"] = bool(body.get("modo_invasivo", True))
            if "modo_offline" in body:
                ESTADO_APP["modo_offline"] = bool(body.get("modo_offline", False))
            if "offline_x" in body:
                ESTADO_APP["offline_x"] = int(body.get("offline_x", 0) or 0)
            if "offline_z" in body:
                ESTADO_APP["offline_z"] = int(body.get("offline_z", 0) or 0)
            self._enviar_json({"ok": True, "modo_offline": ESTADO_APP["modo_offline"]})
        elif self.path == "/api/seed":
            seed_in = str(body.get("seed", "")).strip()
            ESTADO_APP["offline_x"] = int(body.get("offline_x", 0) or 0)
            ESTADO_APP["offline_z"] = int(body.get("offline_z", 0) or 0)
            guardada = core.guardar_semilla_sql(seed_in)
            msg = f"?? Semilla guardada en SQLite: {guardada}" if guardada else "?? Semilla vac?a."
            self._enviar_json({"ok": bool(guardada), "seed": guardada, "mensaje": msg})
        elif self.path == "/api/escanear":
            with LOCK_ESTADO:
                tel = core.obtener_telemetria_completa()
                msg = core.escanear_y_registrar_cofres(tel["x"], tel["y"], tel["z"])
            self._enviar_json({"mensaje": msg})
        elif self.path == "/api/jei":
            q = str(body.get("query", "")).strip()
            iid = str(body.get("item_id", "")).strip()
            modo = str(body.get("modo", "receta")).strip()
            res_jei = consultar_jei_sql(query=q, item_id=iid, modo=modo)
            self._enviar_json(res_jei)
        elif self.path == "/api/receta":
            q = str(body.get("query", "")).strip()
            rec = buscar_receta_visual_sql(q)
            self._enviar_json({"receta": rec})
        elif self.path == "/api/radar":
            with LOCK_ESTADO:
                if ESTADO_APP.get("modo_offline"):
                    ox = int(body.get("offline_x", ESTADO_APP.get("offline_x", 0)) or 0)
                    oz = int(body.get("offline_z", ESTADO_APP.get("offline_z", 0)) or 0)
                    ESTADO_APP["offline_x"], ESTADO_APP["offline_z"] = ox, oz
                    objetivo = str(body.get("estructura") or body.get("opcion") or "village")
                    res_off = core.buscar_estructura_offline(core.obtener_semilla_sql(), objetivo, ox, oz)
                    self._enviar_json({"resultado": res_off})
                    return
                tel = core.obtener_telemetria_completa()
                opcion = str(body.get("opcion", "1"))
                ids_directos = {"village", "ancient_city", "trial_chambers", "fortress", "bastion_remnant", "desert_pyramid", "monument", "mansion"}
                if opcion in ids_directos:
                    target = f"#minecraft:{opcion}" if opcion == "village" else f"minecraft:{opcion}"
                    res = core.enviar_rcon(f"execute at {core.NOMBRE_JUGADOR} run locate structure {target}")
                    m_c = re.search(r"\[(-?\d+),\s*(-?\d+|~),\s*(-?\d+)\]", str(res))
                    if m_c:
                        tx, ty, tz = int(m_c.group(1)), m_c.group(2), int(m_c.group(3))
                        dist, rumbo = core.calcular_direccion(tel["x"], tel["z"], tx, tz)
                        resultado = f"Radar [{opcion}]: Coordenadas X={tx}, Y={ty}, Z={tz} | Distancia: {dist} bloques hacia el {rumbo}."
                    else:
                        resultado = f"Radar [{opcion}]: {res}"
                    self._enviar_json({"resultado": resultado})
                    return
                if opcion == "2":
                    bioma_in = str(body.get("bioma", "jungle")).strip().lower()
                    bioma_id = MAPA_BIOMAS_WEB.get(bioma_in, bioma_in.replace(" ", "_"))
                    target = f"minecraft:{bioma_id}" if ":" not in bioma_id else bioma_id
                    res = core.enviar_rcon(f"execute at {core.NOMBRE_JUGADOR} run locate biome {target}")
                    m_c = re.search(r"\[(-?\d+),\s*(-?\d+|~),\s*(-?\d+)\]", res)
                    if m_c:
                        tx, ty, tz = int(m_c.group(1)), m_c.group(2), int(m_c.group(3))
                        dist, rumbo = core.calcular_direccion(tel["x"], tel["z"], tx, tz)
                        resultado = f"Radar [Bioma ({target})]: Coordenadas X={tx}, Y=Superficie (muestreo {ty}), Z={tz} | Distancia: {dist} bloques hacia el {rumbo}."
                    else:
                        resultado = f"Radar [Bioma ({target})]: {res}"
                else:
                    resultado = core.ejecutar_radar(opcion, tel)
            self._enviar_json({"resultado": resultado})
        elif self.path == "/api/chat":
            pregunta = str(body.get("pregunta", "")).strip()
            if ESTADO_APP.get('modo_offline'):
                _resp_cb = procesar_intencion_offline_chat(str(pregunta))
                if _resp_cb:
                    ESTADO_APP['memoria'].append({'role': 'user', 'content': str(pregunta)})
                    ESTADO_APP['memoria'].append({'role': 'assistant', 'content': _resp_cb})
                    self._enviar_json({'respuesta': responder_con_rag_y_llm(mensaje)})
                    return
            radar_info = str(body.get("radar_info", "")).strip()
            if radar_info:
                pregunta = f"{pregunta} (Datos Radar: {radar_info})"
            t0 = time.time()
            tel = core.obtener_telemetria_completa()
            nombre_idioma_actual = _IDIOMA_ACTIVO_CODE
            def radar_bridge(objetivo: str) -> str:
                obj_l = objetivo.lower().strip()
                mapa_est = {
                    "aldea": "village", "village": "village",
                    "fortaleza": "fortress", "fortress": "fortress",
                    "stronghold": "stronghold", "end": "stronghold",
                    "ancient_city": "ancient_city", "ciudad antigua": "ancient_city",
                    "trial_chamber": "trial_chamber", "bastion": "bastion_remnant"
                }
                clave = mapa_est.get(obj_l, obj_l)
                return core.enviar_rcon(f"locate structure minecraft:{clave}")
            if agente_ai is not None and hasattr(agente_ai, 'ejecutar_agente_cognitivo'):
                resp, tools_usadas, receta_id_tool = agente_ai.ejecutar_agente_cognitivo(
                pregunta=pregunta,
                tel=tel,
                idioma_humano=nombre_idioma_actual,
                catalogo_oficial=_CATALOGO_MOJANG_OFICIAL,
                traducir_fn=traducir_item_es,
                rcon_exec_fn=core.enviar_rcon,
                radar_fn=radar_bridge
                )
            else:
                tools_usadas, receta_id_tool = [], None
                _q = pregunta if 'pregunta' in locals() else (body.get('mensaje', '') if isinstance(body, dict) else '')
                try:
                    _rag_local = MotorRAG('docs_rag')
                    _hits = _rag_local.buscar(str(_q), top_k=3)
                    _partes = []
                    for _item in (_hits or []):
                        _fuente = _item.get('fuente', 'doc') if isinstance(_item, dict) else 'doc'
                        _texto = (_item.get('texto', '') if isinstance(_item, dict) else str(_item)).strip()
                        if _texto:
                            _partes.append('[' + str(_fuente) + '] ' + _texto)
                    resp = '\n\n'.join(_partes) if _partes else 'Modo offline activo: consulta procesada localmente sin conexion a LLM externo.'
                except Exception:
                    resp = 'Modo offline activo: sin conexion a LLM externo.'
            dt = round(time.time() - t0, 2)
            auditoria_txt = f"🧠 Tools: {', '.join(tools_usadas)}" if tools_usadas else "⚡ Respuesta directa"
            receta_vis = None
            if receta_id_tool:
                res_j = consultar_jei_sql(item_id=receta_id_tool, modo="receta")
                if res_j and res_j.get("entradas"):
                    receta_vis = res_j["entradas"][0]
                    receta_vis["id_resultado"] = receta_id_tool
            if not receta_vis:
                receta_vis = buscar_receta_visual_sql(pregunta) or buscar_receta_visual_sql(resp)
            self._enviar_json({
                "respuesta": resp,
                "tiempo": dt,
                "auditoria": auditoria_txt,
                "receta_visual": receta_vis
            })
        else:
            self.send_error(404)
def responder_con_rag_y_llm(mensaje, historial=None):
    rag = obtener_motor_rag()
    hallazgos = rag.buscar(mensaje, top_k=3)
    fuentes = []
    contexto_partes = []
    for h in hallazgos:
        etiqueta = f"{h['fuente']} (frag. {h['fragmento']})"
        if h["fuente"] not in fuentes:
            fuentes.append(h["fuente"])
        contexto_partes.append(f"[{etiqueta}]: {h['texto']}")
    contexto_rag = "\n".join(contexto_partes) if contexto_partes else "Sin fragmentos relevantes en docs_rag."
    base_url = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model_name = os.environ.get("LLM_MODEL", "llama3.1")
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    prompt_sistema = (
        "Eres Minecraft IA Coach. Responde en espanol de forma clara y tecnica. "
        "Prioriza los fragmentos documentales RAG proporcionados y cita las fuentes usadas."
    )
    prompt_usuario = f"Contexto documental (RAG):\n{contexto_rag}\n\nPregunta del usuario: {mensaje}"
    try:
        import requests
        if base_url.endswith("/v1") or "/openai" in base_url:
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            resp = requests.post(
                f"{base_url}/chat/completions",
                headers=headers,
                json={
                    "model": model_name,
                    "messages": [
                        {"role": "system", "content": prompt_sistema},
                        {"role": "user", "content": prompt_usuario},
                    ],
                    "temperature": 0.3,
                },
                timeout=20,
            )
            if resp.ok:
                data = resp.json()
                contenido = data.get("choices", [{}])[0].get("message", {}).get("content", "").strip()
                if contenido:
                    if fuentes and "fuente" not in contenido.lower():
                        contenido += "\n\nFuentes consultadas (RAG): " + ", ".join(fuentes)
                    return contenido
        else:
            resp = requests.post(
                f"{base_url}/api/generate",
                json={
                    "model": model_name,
                    "prompt": f"{prompt_sistema}\n\n{prompt_usuario}",
                    "stream": False,
                },
                timeout=20,
            )
            if resp.ok:
                data = resp.json()
                contenido = (data.get("response") or "").strip()
                if contenido:
                    if fuentes and "fuente" not in contenido.lower():
                        contenido += "\n\nFuentes consultadas (RAG): " + ", ".join(fuentes)
                    return contenido
    except Exception:
        pass
    if hallazgos:
        lineas = ["Respuesta basada en base documental local (RAG):"]
        for h in hallazgos:
            lineas.append(f"- **{h['fuente']}** (fragmento {h['fragmento']}): {h['texto']}")
        return "\n".join(lineas)
    return (
        "No encontre informacion especifica en `docs_rag` ni un servicio LLM activo en este entorno. "
        "Agrega documentos (.md, .txt o .pdf) en `docs_rag/` o configura `LLM_BASE_URL` / `LLM_MODEL`."
    )
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    inicializar_app()
    puerto = int(os.environ.get("PORT", 8080))
    ThreadingHTTPServer.allow_reuse_address = True
    print(f"Escuchando en 0.0.0.0:{puerto}", flush=True)
    servidor = ThreadingHTTPServer(("0.0.0.0", puerto), CoachHTTPHandler)
    url = f"http://localhost:{puerto}"
    print(f"🌐 Dashboard Web listo y estable en: {url}")
    if not os.environ.get("RAILWAY_ENVIRONMENT"):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    servidor.serve_forever()
