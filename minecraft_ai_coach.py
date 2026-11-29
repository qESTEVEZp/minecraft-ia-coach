import sys as _sys
for _stream in (getattr(_sys, "stdout", None), getattr(_sys, "stderr", None)):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

import logging
import math
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from mcrcon import MCRcon
from langchain_ollama import ChatOllama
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

try:
    from config import DB_PATH, SERVER_DIR, RCON_HOST, RCON_PORT, rcon_password, calcular_fase_dia
except ImportError:
    from pathlib import Path as _Path
    DB_PATH = str(_Path(__file__).resolve().parent / "coach_memory.db")
    SERVER_DIR = ""
    RCON_HOST = "127.0.0.1"
    RCON_PORT = 25575
    rcon_password = ""
    def calcular_fase_dia(ticks: int) -> str:
        t = int(ticks) % 24000
        if t < 12000:
            return "Dia"
        elif t < 13800:
            return "Atardecer"
        elif t < 22200:
            return "Noche"
        else:
            return "Amanecer"

log = logging.getLogger(__name__)
RCON_LOCK = threading.Lock()

NOMBRE_JUGADOR = "qESTEVEZp"
DB_NAME = DB_PATH

RADAR_CHUNKBASE = {
    "1": ("Aldea (Village)", "structure", "#minecraft:village"),
    "2": ("Bioma específico", "biome", "CUSTOM_BIOME"),
    "3": ("Fortaleza del Nether (Nether Fortress)", "structure", "minecraft:fortress"),
    "4": ("Cámara de Juicio (Trial Chamber)", "structure", "minecraft:trial_chambers"),
    "5": ("Ruinas de Sendero (Trail Ruins)", "structure", "minecraft:trail_ruins"),
    "6": ("Portal al End (Stronghold)", "structure", "minecraft:stronghold"),
    "7": ("Ciudad Antigua (Ancient City)", "structure", "minecraft:ancient_city"),
    "8": ("Slime Chunk más cercano (Cálculo por Seed)", "slime", "SLIME_CHUNK"),
    "9": ("Puesto de Saqueadores (Pillager Outpost)", "structure", "minecraft:pillager_outpost"),
    "10": ("Mansión del Bosque (Woodland Mansion)", "structure", "minecraft:mansion"),
    "11": ("Tesoro Enterrado (Buried Treasure)", "structure", "minecraft:buried_treasure"),
    "12": ("Portal en Ruinas (Ruined Portal)", "structure", "minecraft:ruined_portal"),
    "13": ("Templo del Desierto (Desert Temple)", "structure", "minecraft:desert_pyramid"),
    "14": ("Mina Abandonada (Mineshaft)", "structure", "#minecraft:mineshaft"),
    "15": ("Monumento Oceánico (Ocean Monument)", "structure", "minecraft:monument"),
    "16": ("Templo de la Jungla (Jungle Temple)", "structure", "minecraft:jungle_pyramid"),
    "17": ("Barco Naufragado (Shipwreck)", "structure", "#minecraft:shipwreck"),
    "18": ("Cabaña de Bruja (Witch Hut)", "structure", "minecraft:swamp_hut"),
    "19": ("Iglú (Igloo)", "structure", "minecraft:igloo"),
    "20": ("Bastión Piglin (Bastion Remnant)", "structure", "minecraft:bastion_remnant"),
    "21": ("Ciudad del End (End City)", "structure", "minecraft:end_city"),
}


def conectar_sql() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


_rcon_cliente = None


def _conectar_rcon():
    """Devuelve el cliente RCON compartido; lo abre si aún no existe. Llamar con RCON_LOCK tomado."""
    global _rcon_cliente
    if _rcon_cliente is None:
        cliente = MCRcon(RCON_HOST, rcon_password(), port=RCON_PORT)
        cliente.connect()
        _rcon_cliente = cliente
    return _rcon_cliente


def _cerrar_rcon():
    global _rcon_cliente
    if _rcon_cliente is not None:
        try:
            _rcon_cliente.disconnect()
        except Exception as e:
            log.debug("Error al cerrar RCON (se ignora): %s", e)
        _rcon_cliente = None


@contextmanager
def sesion_rcon():
    """Acceso exclusivo al RCON para ejecutar varios comandos seguidos (p. ej. un escaneo)."""
    with RCON_LOCK:
        cliente = _conectar_rcon()
        try:
            yield cliente
        except Exception as e:
            log.warning("Error silenciado en sesion_rcon: %s", e)
            _cerrar_rcon()
            raise


def enviar_rcon(comando: str) -> str:
    """Envía un comando. Si la conexión se cayó, reconecta una vez antes de fallar."""
    with RCON_LOCK:
        for intento in (1, 2):
            try:
                return _conectar_rcon().command(comando)
            except Exception as e:
                log.warning("RCON falló con '%s' (intento %d/2): %s", comando, intento, e)
                _cerrar_rcon()
                if intento == 2:
                    raise


def ejecutar_rcon_silencioso(comando: str) -> str:
    """Como enviar_rcon, pero devuelve cadena vacía si falla (para consultas no críticas)."""
    try:
        return enviar_rcon(comando)
    except Exception as e:
        log.warning("Sin respuesta RCON para '%s': %s", comando, e)
        return ""


def parsear_items_nbt(nbt_raw: str) -> dict:
    resumen = {}
    for bloque in re.findall(r'\{[^{}]+\}', nbt_raw):
        m_id = re.search(r'id:\s*"minecraft:([^"]+)"', bloque, re.IGNORECASE)
        m_cnt = re.search(r'\bcount:\s*(\d+)b?', bloque, re.IGNORECASE)
        if m_id and m_cnt:
            nombre = m_id.group(1)
            resumen[nombre] = resumen.get(nombre, 0) + int(m_cnt.group(1))
    return resumen


def combinar_inventarios(*dicts) -> dict:
    total = {}
    for d in dicts:
        for k, v in d.items():
            total[k] = total.get(k, 0) + v
    return total


# --- GESTIÓN SQL DE COFRES Y CACHÉ ---
def escanear_y_registrar_cofres(px: int, py: int, pz: int) -> str:
    conn = conectar_sql()
    cur = conn.cursor()
    cur.execute("DELETE FROM almacen_cofres")
    contenedores = 0
    total_items = 0
    print(f"   🔍 Escaneando contenedores en radio 3 alrededor de X={px}, Y={py}, Z={pz}...")

    with sesion_rcon() as mcr:
        for dx in range(-3, 4):
            for dy in range(-1, 3):
                for dz in range(-3, 4):
                    bx, by, bz = px + dx, py + dy, pz + dz
                    res = mcr.command(f"data get block {bx} {by} {bz} Items")
                    if "has the following block data" in res:
                        clave = f"{bx},{by},{bz}"
                        items = parsear_items_nbt(res)
                        contenedores += 1
                        if not items:
                            cur.execute(
                                "INSERT INTO almacen_cofres (coord_clave, item_id, cantidad) VALUES (?, ?, ?)",
                                (clave, "__vacio__", 0)
                            )
                        else:
                            for item_id, cant in items.items():
                                cur.execute(
                                    "INSERT INTO almacen_cofres (coord_clave, item_id, cantidad) VALUES (?, ?, ?)",
                                    (clave, item_id, cant)
                                )
                                total_items += cant

    conn.commit()
    conn.close()
    return f"SQL actualizado: {contenedores} contenedores registrados en 'almacen_cofres' ({total_items} ítems)."


def leer_inventario_almacen_sql() -> tuple[dict, str]:
    conn = conectar_sql()
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT coord_clave FROM almacen_cofres")
    coords = [r["coord_clave"] for r in cur.fetchall()]
    if not coords:
        conn.close()
        return {}, "0 cofres"

    actualizados = 0
    desde_cache = 0
    with sesion_rcon() as mcr:
        for coord_str in coords:
            bx, by, bz = coord_str.split(",")
            res = mcr.command(f"data get block {bx} {by} {bz} Items")
            if "has the following block data" in res:
                items_vivos = parsear_items_nbt(res)
                cur.execute("DELETE FROM almacen_cofres WHERE coord_clave = ?", (coord_str,))
                if not items_vivos:
                    cur.execute(
                        "INSERT INTO almacen_cofres (coord_clave, item_id, cantidad) VALUES (?, ?, ?)",
                        (coord_str, "__vacio__", 0)
                    )
                else:
                    for item_id, cant in items_vivos.items():
                        cur.execute(
                            "INSERT INTO almacen_cofres (coord_clave, item_id, cantidad) VALUES (?, ?, ?)",
                            (coord_str, item_id, cant)
                        )
                actualizados += 1
            elif "not loaded" in res.lower():
                desde_cache += 1

    conn.commit()
    cur.execute("""
        SELECT item_id, SUM(cantidad) AS total
        FROM almacen_cofres
        WHERE item_id != '__vacio__'
        GROUP BY item_id
    """)
    total_almacen = {r["item_id"]: r["total"] for r in cur.fetchall()}
    conn.close()
    return total_almacen, f"{actualizados} en vivo, {desde_cache} desde caché SQL"


# --- MOTOR DE CONSULTA RELACIONAL SQL (RECETAS + MECÁNICAS) ---
def evaluar_receta_con_madera(insumos: dict, inv_total: dict) -> tuple[bool, dict, list[str]]:
    """Evalúa una receta convirtiendo automáticamente troncos -> tablones (x4) -> palos (x2 por tablón) sin doble conteo."""
    pool = dict(inv_total)
    faltan = {}
    notas = []

    def extraer_madera_tipo(item_planks: str) -> str:
        base = item_planks.replace("_planks", "")
        for sufijo in ("_log", "_wood", "_stem", "_hyphae"):
            if pool.get(base + sufijo, 0) > 0:
                return base + sufijo
        return ""

    # 1. Satisfacer primero tablones (_planks) convirtiendo troncos del mismo tipo si hace falta
    for item, req in insumos.items():
        if item.endswith("_planks"):
            tengo = pool.get(item, 0)
            if tengo < req:
                deficit = req - tengo
                tronco = extraer_madera_tipo(item)
                if tronco:
                    troncos_disp = pool.get(tronco, 0)
                    troncos_usar = min(troncos_disp, math.ceil(deficit / 4))
                    if troncos_usar > 0:
                        pool[tronco] -= troncos_usar
                        pool[item] = tengo + (troncos_usar * 4)
                        notas.append(f"{troncos_usar} {tronco} -> {troncos_usar * 4} {item}")
            if pool.get(item, 0) >= req:
                pool[item] -= req
            else:
                faltan[item] = req - pool.get(item, 0)
                pool[item] = 0

    # 2. Satisfacer palos (stick) usando tablones sobrantes o convirtiendo más troncos (1 tronco = 4 tablones = 8 palos)
    if "stick" in insumos:
        req_sticks = insumos["stick"]
        tengo_sticks = pool.get("stick", 0)
        if tengo_sticks < req_sticks:
            deficit_sticks = req_sticks - tengo_sticks
            tablones_necesarios = math.ceil(deficit_sticks / 2)

            # Usar tablones ya disponibles en el pool
            for k in list(pool.keys()):
                if k.endswith("_planks") and pool[k] > 0 and tablones_necesarios > 0:
                    usar_p = min(pool[k], tablones_necesarios)
                    # Ajustar si es impar y hay más disponibles
                    if usar_p % 2 == 1 and pool[k] > usar_p:
                        usar_p += 1
                    pool[k] -= usar_p
                    ganados = usar_p * 2
                    tengo_sticks += ganados
                    tablones_necesarios = max(0, math.ceil((req_sticks - tengo_sticks) / 2))
                    notas.append(f"{usar_p} {k} -> {ganados} palos")

            # Si aún faltan palos, convertir troncos restantes (1 tronco -> 8 palos)
            if tengo_sticks < req_sticks:
                for k in list(pool.keys()):
                    if k.endswith(("_log", "_wood", "_stem", "_hyphae")) and pool[k] > 0 and tengo_sticks < req_sticks:
                        troncos_usar = min(pool[k], math.ceil((req_sticks - tengo_sticks) / 8))
                        pool[k] -= troncos_usar
                        ganados = troncos_usar * 8
                        tengo_sticks += ganados
                        notas.append(f"{troncos_usar} {k} -> {troncos_usar * 4} tablones -> {ganados} palos")

        if tengo_sticks >= req_sticks:
            pool["stick"] = tengo_sticks - req_sticks
        else:
            faltan["stick"] = req_sticks - tengo_sticks

    # 3. Satisfacer papel (3 cañas -> 3 papeles) y libros (3 papeles + 1 cuero -> 1 libro)
    def asegurar_papel(cant_objetivo: int):
        tengo_p = pool.get("paper", 0)
        if tengo_p < cant_objetivo:
            deficit_p = cant_objetivo - tengo_p
            lotes_disp = pool.get("sugar_cane", 0) // 3
            lotes_usar = min(lotes_disp, math.ceil(deficit_p / 3))
            if lotes_usar > 0:
                cana_usada = lotes_usar * 3
                papel_ganado = lotes_usar * 3
                pool["sugar_cane"] -= cana_usada
                pool["paper"] = tengo_p + papel_ganado
                notas.append(f"{cana_usada} sugar_cane -> {papel_ganado} paper")

    if "book" in insumos:
        req_books = insumos["book"]
        tengo_books = pool.get("book", 0)
        if tengo_books < req_books:
            deficit_books = req_books - tengo_books
            asegurar_papel(deficit_books * 3)
            libros_posibles = min(deficit_books, pool.get("leather", 0), pool.get("paper", 0) // 3)
            if libros_posibles > 0:
                pool["leather"] -= libros_posibles
                pool["paper"] -= libros_posibles * 3
                tengo_books += libros_posibles
                notas.append(f"{libros_posibles * 3} paper + {libros_posibles} leather -> {libros_posibles} book")
        if tengo_books >= req_books:
            pool["book"] = tengo_books - req_books
        else:
            faltan["book"] = req_books - tengo_books

    if "paper" in insumos:
        req_paper = insumos["paper"]
        asegurar_papel(req_paper)
        if pool.get("paper", 0) >= req_paper:
            pool["paper"] -= req_paper
        else:
            faltan["paper"] = req_paper - pool.get("paper", 0)

    # 4. Evaluar descomposición de bloques (1:9), fundición de minerales crudos (1:1) y resto de ingredientes
    bloques_compactos = {
        "iron_ingot": "iron_block",
        "gold_ingot": "gold_block",
        "copper_ingot": "copper_block",
        "diamond": "diamond_block",
        "redstone": "redstone_block",
        "coal": "coal_block",
        "emerald": "emerald_block",
        "lapis_lazuli": "lapis_block",
    }
    fundibles = {
        "iron_ingot": "raw_iron",
        "gold_ingot": "raw_gold",
        "copper_ingot": "raw_copper",
    }
    tiene_horno = pool.get("furnace", 0) > 0 or pool.get("blast_furnace", 0) > 0

    for item, req in insumos.items():
        if item.endswith("_planks") or item in ("stick", "paper", "book"):
            continue
        tengo = pool.get(item, 0)

        # Primero descomponer bloques compactos (1 bloque = 9 unidades)
        if tengo < req and item in bloques_compactos:
            bloque = bloques_compactos[item]
            bloques_disp = pool.get(bloque, 0)
            if bloques_disp > 0:
                bloques_usar = min(bloques_disp, math.ceil((req - tengo) / 9))
                pool[bloque] -= bloques_usar
                ganados = bloques_usar * 9
                tengo += ganados
                notas.append(f"descomponer {bloques_usar} {bloque} -> {ganados} {item}")

        # Luego fundir mineral crudo si aún falta (1 crudo = 1 lingote)
        if tengo < req and item in fundibles:
            crudo = fundibles[item]
            crudo_disp = pool.get(crudo, 0)
            if crudo_disp > 0:
                usar_crudo = min(crudo_disp, req - tengo)
                pool[crudo] -= usar_crudo
                tengo += usar_crudo
                aviso_horno = "" if tiene_horno else " (necesitas fundirlo en un horno)"
                notas.append(f"fundir {usar_crudo} {crudo} -> {usar_crudo} {item}{aviso_horno}")

        if tengo >= req:
            pool[item] = tengo - req
        else:
            faltan[item] = req - tengo

    return (len(faltan) == 0), faltan, notas
def consultar_base_sql(consulta: str, inv_total: dict) -> str:
    conn = conectar_sql()
    cur = conn.cursor()
    q_low = consulta.lower()

    # 1. Análisis relacional masivo: ¿Qué puedo craftear con lo que tengo?
    if any(p in q_low for p in ("que puedo craftear", "qué puedo craftear", "crafteos", "recomienda", "que hago con", "qué hago con", "fabricar")):
        cur.execute("""
            SELECT r.id_receta, r.item_resultado, i_res.nombre_display AS nombre_res,
                   r.cantidad_resultado, r.tipo_crafteo, r.patron_visual,
                   ri.item_ingrediente, ri.cantidad_requerida
            FROM recetas r
            JOIN items i_res ON r.item_resultado = i_res.id_item
            JOIN receta_ingredientes ri ON r.id_receta = ri.id_receta
        """)
        recetas_map = {}
        for row in cur.fetchall():
            rid = row["id_receta"]
            if rid not in recetas_map:
                recetas_map[rid] = {
                    "item": row["item_resultado"],
                    "nombre": row["nombre_res"],
                    "cant": row["cantidad_resultado"],
                    "tipo": row["tipo_crafteo"],
                    "patron": row["patron_visual"],
                    "insumos": {}
                }
            recetas_map[rid]["insumos"][row["item_ingrediente"]] = row["cantidad_requerida"]

        ignorar = ("rail", "button", "pressure_plate", "trapdoor", "fence", "sign", "slab", "stairs", "wall", "banner", "carpet", "terracotta", "concrete", "wool", "dye", "nugget", "ingot", "block", "tripwire")
        prioridad = ("pickaxe", "sword", "axe", "shield", "bucket", "chestplate", "helmet", "leggings", "boots", "furnace", "enchanting", "bookshelf", "book", "anvil", "bow", "bed", "chest", "torch", "compass", "spyglass", "boat")

        listos_100 = {}
        casi_listos = {}
        for rec in recetas_map.values():
            clave_item = rec["item"]
            if any(x in clave_item for x in ignorar) and not any(p in clave_item for p in prioridad):
                continue
            es_listo, faltan, notas_conv = evaluar_receta_con_madera(rec["insumos"], inv_total)
            tiene_algo = any(inv_total.get(k, 0) > 0 for k in rec["insumos"]) or bool(notas_conv)
            es_prio = any(p in clave_item for p in prioridad)
            conv_txt = f" [Conversión: {'; '.join(notas_conv)}]" if notas_conv else ""

            if es_listo and clave_item not in listos_100:
                ins_txt = ", ".join(f"{k} x{v}" for k, v in rec["insumos"].items())
                listos_100[clave_item] = (es_prio, f"- [LISTO] {rec['nombre']} (x{rec['cant']}) -> Usa: {ins_txt}{conv_txt}")
            elif tiene_algo and clave_item not in listos_100 and clave_item not in casi_listos:
                faltan_txt = ", ".join(f"{k} (faltan {c})" for k, c in faltan.items())
                casi_listos[clave_item] = (es_prio, f"- [CASI LISTO] {rec['nombre']} -> Te falta: {faltan_txt}{conv_txt}")

        conn.close()
        ord_listos = [txt for _, txt in sorted(listos_100.values(), key=lambda x: x[0], reverse=True)][:6]
        ord_parcial = [txt for _, txt in sorted(casi_listos.values(), key=lambda x: x[0], reverse=True)][:5]

        salida = ["### CRAFTEOS FILTRADOS POR UTILIDAD SURVIVAL (SQL):"]
        salida.append("1. Puedes fabricar YA MISMO:\n" + ("\n".join(ord_listos) if ord_listos else "- Ninguno completo aún."))
        salida.append("2. Te falta poco para fabricar:\n" + ("\n".join(ord_parcial) if ord_parcial else "- Ninguno parcial."))
        return "\n\n".join(salida)

    # 2. Búsqueda de recetas específicas y mecánicas en SQL (con traducción ES -> EN)
    diccionario_es_en = {
        "mesa": "crafting_table", "crafteo": "crafting_table", "pico": "pickaxe",
        "espada": "sword", "hacha": "axe", "pala": "shovel", "azada": "hoe",
        "horno": "furnace", "cofre": "chest", "cubo": "bucket", "balde": "bucket",
        "escudo": "shield", "cama": "bed", "antorcha": "torch", "antorchas": "torch",
        "palo": "stick", "palos": "stick", "tablon": "planks", "tablones": "planks",
        "madera": "planks", "casco": "helmet", "pechera": "chestplate",
        "pantalones": "leggings", "botas": "boots", "arco": "bow", "flecha": "arrow",
        "yunque": "anvil", "encantamientos": "enchanting_table", "bote": "boat",
        "brujula": "compass", "reloj": "clock", "piston": "piston", "cana": "sugar_cane"
    }
    stop_words = {"como", "cómo", "hace", "hacer", "craftea", "crafteo", "necesito", "para", "una", "unos", "los", "las", "del", "que", "qué", "donde", "dónde"}
    tokens_raw = [t for t in re.findall(r"\w+", q_low) if len(t) > 2 and t not in stop_words]
    tokens = []
    for t in tokens_raw:
        tokens.append(diccionario_es_en.get(t, t))
    bloques = []

    if tokens:
        condiciones_rec = " OR ".join(["r.item_resultado LIKE ? OR i.nombre_display LIKE ?" for _ in tokens])
        params_rec = []
        for t in tokens:
            params_rec.extend([f"%{t}%", f"%{t}%"])

        cur.execute(f"""
            SELECT r.id_receta, r.item_resultado, i.nombre_display, r.cantidad_resultado, r.tipo_crafteo, r.patron_visual
            FROM recetas r
            JOIN items i ON r.item_resultado = i.id_item
            WHERE {condiciones_rec}
            LIMIT 4
        """, params_rec)
        recetas_encontradas = cur.fetchall()

        for r in recetas_encontradas:
            cur.execute("SELECT item_ingrediente, cantidad_requerida FROM receta_ingredientes WHERE id_receta = ?", (r["id_receta"],))
            ings_dict = {row["item_ingrediente"]: row["cantidad_requerida"] for row in cur.fetchall()}
            es_listo, faltan, notas_conv = evaluar_receta_con_madera(ings_dict, inv_total)

            estado_general = "LISTO PARA FABRICAR" if es_listo else "FALTAN: " + ", ".join(f"{k} ({v})" for k, v in faltan.items())
            conv_str = f" | Conversión automática: {'; '.join(notas_conv)}" if notas_conv else ""

            patron = r["patron_visual"] or ""
            filas = patron.split(" / ")
            cols = max((len(f.split(" | ")) for f in filas), default=1)
            donde = "Inventario personal (tecla E, cuadrícula 2x2)" if (len(filas) <= 2 and cols <= 2) else "Mesa de Crafteo (cuadrícula 3x3)"

            bloques.append(
                f"### [Receta SQL] {r['nombre_display']} ({r['item_resultado']} x{r['cantidad_resultado']})\n"
                f"- Dónde se fabrica: {donde}\n"
                f"- Patrón exacto: {patron}\n"
                f"- Estado con tu inventario: {estado_general}{conv_str}"
            )

        cur.execute("SELECT categoria, nivel_jugador, titulo, tags, contenido, protip_reddit FROM enciclopedia_mecanicas")
        puntuados_mec = []
        for m in cur.fetchall():
            score = 0
            t_tit = (m["titulo"] or "").lower()
            t_tag = (m["tags"] or "").lower()
            t_con = (m["contenido"] or "").lower()
            for t in tokens:
                if t in t_tag:
                    score += 5
                if t in t_tit:
                    score += 4
                if t in t_con:
                    score += 2
            if score > 0:
                puntuados_mec.append((score, m))
        puntuados_mec.sort(key=lambda x: x[0], reverse=True)
        for _, m in puntuados_mec[:3]:
            tip_extra = f"\n💡 {m['protip_reddit']}" if m["protip_reddit"] else ""
            bloques.append(f"### [{m['categoria']} | Nivel: {m['nivel_jugador']}] {m['titulo']}\n{m['contenido']}{tip_extra}")

    if not bloques:
        cur.execute("SELECT categoria, titulo, contenido FROM enciclopedia_mecanicas WHERE id IN ('progresion_survival', 'mineria_capas_optimas')")
        for m in cur.fetchall():
            bloques.append(f"### [{m['categoria']}] {m['titulo']}\n{m['contenido']}")

    conn.close()
    return "\n\n".join(bloques)



def obtener_telemetria_completa() -> dict:
    datos = {
        "x": 0, "y": 64, "z": 0, "vida": "?", "hambre": "?",
        "hora_ticks": 0, "es_noche": False, "fase_dia": "Día",
        "inv_bolsillos": {}, "inv_ender": {}, "inv_cofres": {}, "inv_total": {},
        "estado_cofres": ""
    }
    try:
        pos_raw = enviar_rcon(f"data get entity {NOMBRE_JUGADOR} Pos")
        m_pos = re.search(r"\[([-\d.]+)d,\s*([-\d.]+)d,\s*([-\d.]+)d\]", pos_raw)
        if m_pos:
            datos["x"] = int(float(m_pos.group(1)))
            datos["y"] = int(float(m_pos.group(2)))
            datos["z"] = int(float(m_pos.group(3)))

        hp_raw = enviar_rcon(f"data get entity {NOMBRE_JUGADOR} Health")
        m_hp = re.search(r":\s*([\d.]+)f", hp_raw)
        if m_hp:
            datos["vida"] = f"{float(m_hp.group(1)):.1f}/20"

        food_raw = enviar_rcon(f"data get entity {NOMBRE_JUGADOR} foodLevel")
        m_food = re.search(r":\s*(\d+)", food_raw)
        if m_food:
            datos["hambre"] = f"{m_food.group(1)}/20"

        time_raw = enviar_rcon("time query time")
        m_time = re.search(r"(\d+)", str(time_raw))
        if m_time:
            fase_dia, es_noche, ticks_norm = calcular_fase_dia(int(m_time.group(1)))
            datos["hora_ticks"] = ticks_norm
            datos["ticks_dia"] = ticks_norm
            datos["es_noche"] = es_noche
            datos["fase_dia"] = fase_dia

        inv_raw = enviar_rcon(f"data get entity {NOMBRE_JUGADOR} Inventory")
        datos["inv_bolsillos"] = parsear_items_nbt(inv_raw)

        ender_raw = enviar_rcon(f"data get entity {NOMBRE_JUGADOR} EnderItems")
        datos["inv_ender"] = parsear_items_nbt(ender_raw)

        inv_cofres_base, estado_cofres = leer_inventario_almacen_sql()
        datos["inv_cofres"] = combinar_inventarios(inv_cofres_base, datos["inv_ender"])
        datos["estado_cofres"] = estado_cofres
        datos["inv_total"] = combinar_inventarios(datos["inv_bolsillos"], datos["inv_cofres"])
    except Exception as e:
        datos["error"] = str(e)
    return datos


def calcular_direccion(x1: int, z1: int, x2: int, z2: int) -> tuple[int, str]:
    dx = x2 - x1
    dz = z2 - z1
    dist = int(math.hypot(dx, dz))
    angulo = math.degrees(math.atan2(-dx, dz)) % 360
    sectores = [
        "Sur (+Z)", "Suroeste (-X, +Z)", "Oeste (-X)", "Noroeste (-X, -Z)",
        "Norte (-Z)", "Noreste (+X, -Z)", "Este (+X)", "Sureste (+X, +Z)"
    ]
    idx = int((angulo + 22.5) // 45) % 8
    return dist, sectores[idx]


def es_slime_chunk(seed: int, chunk_x: int, chunk_z: int) -> bool:
    def int32(val):
        val &= 0xFFFFFFFF
        return val - 0x100000000 if val & 0x80000000 else val

    term1 = int32(chunk_x * chunk_x * 0x4C1906)
    term2 = int32(chunk_x * 0x5AC0DB)
    term3 = int32(chunk_z * chunk_z) * 0x4307A7
    term4 = int32(chunk_z * 0x5F24F)
    s = (seed + term1 + term2 + term3 + term4) ^ 0x3AD8025F
    java_seed = (s ^ 0x5DEECE66D) & ((1 << 48) - 1)

    while True:
        java_seed = (java_seed * 0x5DEECE66D + 0xB) & ((1 << 48) - 1)
        bits = java_seed >> 17
        val = bits % 10
        if bits - val + 9 >= 0:
            return val == 0


def buscar_slime_chunk_cercano(px: int, pz: int) -> str:
    seed_raw = enviar_rcon("seed")
    m_seed = re.search(r"\[(-?\d+)\]", seed_raw)
    if not m_seed:
        return f"No se pudo leer la semilla: {seed_raw}"
    seed = int(m_seed.group(1))
    cx0, cz0 = px // 16, pz // 16

    for radio in range(0, 25):
        for dx in range(-radio, radio + 1):
            for dz in range(-radio, radio + 1):
                if abs(dx) != radio and abs(dz) != radio:
                    continue
                cx, cz = cx0 + dx, cz0 + dz
                if es_slime_chunk(seed, cx, cz):
                    bx, bz = cx * 16 + 8, cz * 16 + 8
                    dist, rumbo = calcular_direccion(px, pz, bx, bz)
                    return (
                        f"Slime Chunk [{cx}, {cz}] -> Centro en X={bx}, Z={bz} "
                        f"(a {dist} bloques hacia el {rumbo}). Excava debajo de Y=40."
                    )
    return "No se halló un Slime Chunk cercano."


def ejecutar_radar(opcion: str, telemetria: dict) -> str:
    nombre, tipo, target = RADAR_CHUNKBASE[opcion]
    px, pz = telemetria["x"], telemetria["z"]

    if tipo == "slime":
        return buscar_slime_chunk_cercano(px, pz)

    if target == "CUSTOM_BIOME":
        mapa_biomas = {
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
        print("   🌲 Biomas comunes: jungla, cerezo, desierto, mesa, pantano, manglar, sabana, hongos, oscuro, cuevas frondosas")
        bioma_in = input("   🌲 Escribe el bioma en español o ID en inglés: ").strip().lower()
        bioma_id = mapa_biomas.get(bioma_in, bioma_in.replace(" ", "_"))
        target = f"minecraft:{bioma_id}" if ":" not in bioma_id else bioma_id
        nombre = f"Bioma ({target})"

    res = enviar_rcon(f"execute at {NOMBRE_JUGADOR} run locate {tipo} {target}")
    m_coords = re.search(r"\[(-?\d+),\s*(-?\d+|~),\s*(-?\d+)\]", res)
    if m_coords:
        tx, ty, tz = int(m_coords.group(1)), m_coords.group(2), int(m_coords.group(3))
        dist, rumbo = calcular_direccion(px, pz, tx, tz)
        if ty == "~":
            altura_txt = "Y=Superficie (terreno sin generar aún)"
        elif tipo == "biome" and not any(b in target for b in ("lush_caves", "dripstone_caves", "deep_dark")):
            altura_txt = f"Y=Superficie (muestreo 3D en Y={ty})"
        else:
            altura_txt = f"Y={ty}"
        return f"Radar [{nombre}]: Coordenadas X={tx}, {altura_txt}, Z={tz} | Distancia: {dist} bloques hacia el {rumbo}."
    return f"Radar [{nombre}]: {res}"


agente_coach = ChatOllama(
    model="qwen2.5:14b",
    temperature=0.2,
    num_ctx=4096,
    num_predict=700,
    keep_alive="15m",
)

agente_auditor = ChatOllama(
    model="llama3.2:3b",
    temperature=0.0,
    num_ctx=1024,
    num_predict=80,
    keep_alive="15m",
)


def auditar_zero_cheats(texto_coach: str) -> tuple[bool, str]:
    prohibidos = ["/give", "/tp ", "/teleport", "/gamemode", "/summon", "/fill"]
    for p in prohibidos:
        if p in texto_coach.lower():
            return False, f"RECHAZADO: Contiene comando de trampa '{p}'."

    veredicto = agente_auditor.invoke([
        SystemMessage(content="Eres el Auditor Zero-Cheats de Minecraft Survival. Si el texto NO da ítems gratis ni teletransporte, responde SOLO: APROBADO"),
        HumanMessage(content=texto_coach),
    ]).content.strip()
    return veredicto.upper().startswith("APROBADO"), veredicto


def resumen_estadisticas_sql(*args, **kwargs):
    import sqlite3
    default = {'total_items': 0, 'total_recetas': 0, 'items': 0, 'recetas': 0, 'estado': 'offline'}
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        tablas = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        total_items = cur.execute('SELECT COUNT(*) FROM items').fetchone()[0] if 'items' in tablas else 0
        total_recetas = cur.execute('SELECT COUNT(*) FROM recetas').fetchone()[0] if 'recetas' in tablas else 0
        conn.close()
        return {'total_items': total_items, 'total_recetas': total_recetas, 'items': total_items, 'recetas': total_recetas, 'estado': 'ok'}
    except Exception:
        return default
def obtener_estado_ruta_estructurado(telemetria: dict, modo_invasivo: bool) -> dict:
    inv = telemetria["inv_total"]
    items = set(inv.keys())

    tiene_madera = any(any(p in k for p in ("log", "wood", "planks", "stick", "crafting_table")) for k in items)
    tiene_piedra_o_horno = any(any(p in k for p in ("cobblestone", "stone_pickaxe", "furnace", "iron_")) for k in items)
    tiene_hierro_equipo = any(k in items for k in ("iron_pickaxe", "iron_sword", "iron_chestplate", "shield")) or inv.get("iron_ingot", 0) >= 3
    tiene_diamante = any("diamond" in k for k in items)
    tiene_cama = any(k.endswith("_bed") for k in items)
    comidas = ("bread", "cooked_beef", "cooked_porkchop", "cooked_chicken", "cooked_mutton", "cooked_salmon", "cooked_cod", "apple", "baked_potato", "golden_carrot")
    total_comida = sum(inv.get(c, 0) for c in comidas)

    if not tiene_madera:
        num_etapa, titulo_etapa = 1, "Madera y Mesa"
        accion_corta = "Tala 4-5 troncos, presiona 'E' para hacer tablones y crea una Mesa de Crafteo (2x2)."
        recetas_clave = ["oak_planks", "crafting_table", "stick", "wooden_pickaxe"]
    elif not tiene_piedra_o_horno:
        num_etapa, titulo_etapa = 2, "Piedra y Horno"
        accion_corta = "Haz Pico de Madera, pica 15 de piedra y crea Pico de Piedra, Espada y Horno."
        recetas_clave = ["wooden_pickaxe", "stone_pickaxe", "stone_sword", "furnace"]
    elif not tiene_hierro_equipo:
        num_etapa, titulo_etapa = 3, "Era del Hierro"
        accion_corta = "Mina hierro (capa Y=16), fúndelo y fabrica Pico de Hierro, Escudo y Cubo."
        recetas_clave = ["iron_pickaxe", "shield", "bucket", "iron_chestplate"]
    elif not tiene_diamante:
        num_etapa, titulo_etapa = 4, "Diamantes (Y=-58)"
        accion_corta = "Baja a capa Y=-58 con Pico de Hierro y antorchas para conseguir 5 diamantes."
        recetas_clave = ["diamond_pickaxe", "diamond_sword", "enchanting_table"]
    else:
        num_etapa, titulo_etapa = 5, "Nether y Encantamientos"
        accion_corta = "Prepara Mesa de Encantamientos, pociones y portal al Nether."
        recetas_clave = ["enchanting_table", "bookshelf", "brewing_stand", "flint_and_steel"]

    aldea_info = None
    if modo_invasivo:
        try:
            cache = getattr(evaluar_ruta_principiante, "_cache_aldea", None)
            px, pz = telemetria["x"], telemetria["z"]
            if not cache or math.hypot(px - cache["px"], pz - cache["pz"]) > 100:
                res_aldea = enviar_rcon(f"execute at {NOMBRE_JUGADOR} run locate structure #minecraft:village")
                m_c = re.search(r"\[(-?\d+),\s*(-?\d+|~),\s*(-?\d+)\]", res_aldea)
                if m_c:
                    cache = {"px": px, "pz": pz, "ax": int(m_c.group(1)), "az": int(m_c.group(3))}
                    evaluar_ruta_principiante._cache_aldea = cache
            if cache:
                dist_a, rumbo_a = calcular_direccion(px, pz, cache["ax"], cache["az"])
                aldea_info = {"x": cache["ax"], "z": cache["az"], "dist": dist_a, "rumbo": rumbo_a}
        except Exception as e:
            log.warning("Error silenciado en obtener_estado_ruta_estructurado: %s", e)

    # Consultar recetas exactas de la etapa desde SQLite para evitar alucinaciones
    recetas_sql_etapa = []
    try:
        conn = conectar_sql()
        cur = conn.cursor()
        placeholders = ",".join("?" for _ in recetas_clave)
        cur.execute(f"SELECT item_resultado, cantidad_resultado, patron_visual FROM recetas WHERE item_resultado IN ({placeholders}) GROUP BY item_resultado", recetas_clave)
        for r in cur.fetchall():
            recetas_sql_etapa.append(f"{r['item_resultado']} (x{r['cantidad_resultado']}): {r['patron_visual']}")
        conn.close()
    except Exception as e:
        log.warning("Error silenciado en obtener_estado_ruta_estructurado: %s", e)

    return {
        "num_etapa": num_etapa,
        "titulo_etapa": titulo_etapa,
        "accion_corta": accion_corta,
        "comida": total_comida,
        "tiene_cama": tiene_cama,
        "aldea": aldea_info,
        "recetas_sql_etapa": recetas_sql_etapa
    }


def evaluar_ruta_principiante(telemetria: dict, modo_invasivo: bool) -> str:
    est = obtener_estado_ruta_estructurado(telemetria, modo_invasivo)
    lineas = [f"- ETAPA {est['num_etapa']}/5 ({est['titulo_etapa']}): {est['accion_corta']}"]
    if est["recetas_sql_etapa"]:
        lineas.append("- RECETAS EXACTAS DE ESTA ETAPA (SQL): " + " | ".join(est["recetas_sql_etapa"]))
    if est["comida"] < 5:
        lineas.append(f"- Comida baja ({est['comida']} uds): busca animales o cultivos en una aldea.")
    if telemetria.get("es_noche"):
        if est["tiene_cama"]:
            lineas.append("🌙 EMERGENCIA NOCTURNA: Pon tu cama en el suelo y duerme ahora mismo.")
        elif est["aldea"] and est["aldea"]["dist"] <= 250:
            a = est["aldea"]
            lineas.append(f"🌙 EMERGENCIA NOCTURNA: Corre a la aldea en X={a['x']}, Z={a['z']} ({a['dist']} bloques al {a['rumbo']}) y entra a una casa.")
        else:
            lineas.append("🌙 EMERGENCIA NOCTURNA: No tienes cama ni aldea muy cerca. Cava 3 bloques en una pared/suelo, tapa dejando 1 hueco arriba y pon antorcha.")
    elif not est["tiene_cama"]:
        lineas.append("- Sin cama aún: consigue 3 de lana del mismo color + 3 tablones.")
    if est["aldea"] and not telemetria.get("es_noche"):
        a = est["aldea"]
        lineas.append(f"- Aldea más cercana: X={a['x']}, Z={a['z']} (a {a['dist']} bloques hacia el {a['rumbo']}).")
    return "\n".join(lineas)

def mostrar_menu_radar():
    print("\n🧭 RADAR CHUNKBASE + BASE DE DATOS RELACIONAL SQL:")
    print("  [Populares & Nuevos]  1. Aldea   2. Bioma   3. Nether Fortress   4. Trial Chamber   5. Trail Ruins")
    print("  [Overworld]           6. Stronghold   7. Ancient City   8. Slime Chunk   9. Pillager Outpost   10. Mansion")
    print("                        11. Tesoro Enterrado   12. Ruined Portal   13. Templo Desierto   14. Mineshaft")
    print("                        15. Monumento Oceánico   16. Templo Jungla   17. Barco   18. Witch Hut   19. Iglú")
    print("  [Nether & End]        20. Bastion Remnant   21. End City")
    print("  [Almacén SQL]         Escribe 'escanear' junto a tus cofres para guardarlos en SQLite.")
    print("-" * 92)


if __name__ == "__main__":
    print("\n🎒 MINECRAFT AI SURVIVAL COACH + SQLITE RELACIONAL (Qwen 14B + Llama 3.2 3B + RCON)")
    print(f"Jugador: {NOMBRE_JUGADOR} | Motor DB: {resumen_estadisticas_sql()}")

    print("\n🎚️  CONFIGURA EL NIVEL DE ASISTENCIA DE LA IA:")
    print("  1. MODO PRINCIPIANTE / GUÍA EXTREMA (Te lleva de la mano paso a paso, ubica aldeas, comida y explica todo desde cero)")
    print("  2. MODO COPILOTO / DISCRETO (Solo responde tus dudas y te da recordatorios puntuales sin interrumpir)")
    sel_modo = input("Elige tu modo (1 o 2) [por defecto 1]: ").strip()
    modo_invasivo = (sel_modo != "2")
    nombre_modo = "GUÍA EXTREMA (Principiante)" if modo_invasivo else "COPILOTO DISCRETO (Atento)"
    print(f"✅ Perfil activo: {nombre_modo}\n")

    memoria_conversacion = []
    while True:
        mostrar_menu_radar()
        entrada = input("Elige Radar (1-21), 'escanear' cofres, o haz tu consulta ('salir' para cerrar): ").strip()
        if not entrada:
            continue
        if entrada.lower() in ("salir", "exit", "quit"):
            break

        if entrada.lower() == "modo":
            modo_invasivo = not modo_invasivo
            nombre_modo = "GUÍA EXTREMA (Principiante)" if modo_invasivo else "COPILOTO DISCRETO (Atento)"
            print(f"   🔄 Perfil cambiado a: {nombre_modo}")
            continue

        print("\n📡 Leyendo telemetría e inventario total (Bolsillos + Ender Chest + SQL)...")
        telemetria = obtener_telemetria_completa()

        if entrada.lower() in ("escanear", "cofres", "almacen"):
            msg_scan = escanear_y_registrar_cofres(telemetria["x"], telemetria["y"], telemetria["z"])
            print(f"   ✅ {msg_scan}")
            continue

        bolsillos_str = ", ".join(f"{k} (x{v})" for k, v in telemetria["inv_bolsillos"].items()) or "Vacío"
        cofres_str = ", ".join(f"{k} (x{v})" for k, v in telemetria["inv_cofres"].items()) or "Ninguno registrado"
        print(f"   Posición: X={telemetria['x']}, Y={telemetria['y']}, Z={telemetria['z']} | Vida: {telemetria['vida']} | Hambre: {telemetria['hambre']}")
        print(f"   Bolsillos: {bolsillos_str}")
        print(f"   Cofres/Ender ({telemetria['estado_cofres']}): {cofres_str}")

        resultado_radar = ""
        consulta_sql = entrada
        if entrada in RADAR_CHUNKBASE:
            print("🔎 Escaneando mundo...")
            resultado_radar = ejecutar_radar(entrada, telemetria)
            print(f"   📍 {resultado_radar}")
            if "Can't find element" in resultado_radar or "Could not find" in resultado_radar:
                print("   ⚠️  No se encontró ese objetivo. Intenta con otro nombre.")
                continue
            peticion_usuario = f"Ubicación detectada: {resultado_radar}. Guíame hacia allá y evalúa si con mis ítems en bolsillos y cofres estoy listo para el viaje."
            consulta_sql = f"progresion estructura {resultado_radar}"
        else:
            peticion_usuario = entrada

        consulta_enriquecida = f"{memoria_conversacion[-1]} {consulta_sql}" if (memoria_conversacion and len(consulta_sql.split()) <= 5) else consulta_sql
        contexto_sql = consultar_base_sql(consulta_enriquecida, telemetria["inv_total"])
        print("🗄️  Consultando base de datos relacional SQLite...")

        tiene_madera = any(
            any(palabra in item for palabra in ("log", "wood", "planks", "stick", "crafting_table"))
            for item in telemetria["inv_total"].keys()
        )
        alerta_basica = ""
        if not tiene_madera:
            alerta_basica = (
                "\n\n⚠️ [ALERTA DE DEPENDENCIA BÁSICA]: El jugador NO tiene madera (troncos, tablones, palos ni mesa de crafteo) "
                "en bolsillos ni en cofres. Sin madera es imposible fabricar herramientas, antorchas o mesas."
            )
        contexto_sql += alerta_basica
        ruta_info = evaluar_ruta_principiante(telemetria, modo_invasivo)
        contexto_sql += f"\n\n### RUTA DE PROGRESIÓN Y ENTORNO EN VIVO:\n{ruta_info}"

        prompt_sistema = (
            "ROL: Eres un amigo experto en Minecraft que aconseja al jugador en español claro, natural y sencillo.\n"
            "MISIÓN: Explicar qué tiene, qué le conviene fabricar y cuál es su siguiente paso usando [RESULTADOS DE BASE DE DATOS SQL].\n\n"
            "REGLAS OBLIGATORIAS DE LENGUAJE:\n"
            "1. TRADUCE SIEMPRE al español los nombres de todos los ítems (ej: di 'Cubo de agua' en vez de 'Bucket', 'Pechera de hierro' en vez de 'Iron Chestplate', 'Palos' en vez de 'sticks', 'Caparazón de nautilo' en vez de 'nautilus_shell'). JAMÁS escribas códigos con guiones bajos.\n"
            "2. Si aparece [ALERTA DE DEPENDENCIA BÁSICA] indicando que no tiene madera, tu PRIMER paso obligatorio debe ser decirle que tale árboles para sacar troncos, tablones, palos y hacer una mesa de crafteo antes de intentar fabricar cualquier otra cosa.\n"
            "3. Nada de listas largas ni relleno: elige MÁXIMO 3 objetos realmente útiles para sobrevivir y explica en 1 frase sencilla cómo se hacen y para qué sirven.\n"
            "3. Sé breve, directo y fácil de leer (máximo 10 líneas en total).\n"
            "4. PROHIBIDO sugerir comandos o trucos (/give, /tp, /gamemode)."
        )

        mensaje_usuario = (
            f"[TELEMETRÍA EN VIVO]:\n"
            f"- Coordenadas: X={telemetria['x']}, Y={telemetria['y']}, Z={telemetria['z']}\n"
            f"- Salud: {telemetria['vida']} | Hambre: {telemetria['hambre']}\n"
            f"- Ítems en Bolsillos: {bolsillos_str}\n"
            f"- Ítems en Cofres/Ender ({telemetria['estado_cofres']}): {cofres_str}\n"
            f"{resultado_radar}\n\n"
            f"[RESULTADOS DE BASE DE DATOS SQL]:\n{contexto_sql}\n\n"
            f"[CONSULTA DEL JUGADOR]:\n{peticion_usuario}"
        )

        t0 = time.time()
        print("\n🧠 [Coach Qwen 14B] Generando guía táctica:\n")
        respuesta_coach = ""
        for chunk in agente_coach.stream([SystemMessage(content=prompt_sistema), HumanMessage(content=mensaje_usuario)]):
            if chunk.content:
                print(chunk.content, end="", flush=True)
                respuesta_coach += chunk.content
        print(f"\n\n⏱️  Tiempo Coach: {time.time() - t0:.1f}s")

        memoria_conversacion.append(peticion_usuario)
        if len(memoria_conversacion) > 2:
            memoria_conversacion.pop(0)
        aprobado, veredicto = auditar_zero_cheats(respuesta_coach)
        print(f"🛡️  Auditor Zero-Cheats (Llama 3.2 3B): {veredicto}")

        if aprobado:
            try:
                resumen_chat = resultado_radar if resultado_radar else "Guía táctica SQL lista en tu consola."
                enviar_rcon(f'tellraw {NOMBRE_JUGADOR} {{"text":"[AI Coach] {resumen_chat}","color":"aqua"}}')
            except Exception as e:
                log.warning("Error silenciado en mostrar_menu_radar: %s", e)
        print("=" * 92)


# --- SOPORTE OFFLINE: SEMILLA SQLITE + CHUNK BASE DETERMINISTA ---
def _asegurar_tabla_mundo():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS configuracion_mundo (
                clave TEXT PRIMARY KEY,
                valor TEXT
            )
        """)
        conn.commit()

def guardar_semilla_sql(semilla: str) -> str:
    _asegurar_tabla_mundo()
    s = str(semilla).strip()
    if not s:
        return ""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO configuracion_mundo (clave, valor) VALUES ('seed', ?)",
            (s,)
        )
        conn.commit()
    return s

def obtener_semilla_sql() -> str:
    _asegurar_tabla_mundo()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT valor FROM configuracion_mundo WHERE clave = 'seed'").fetchone()
    return row[0] if row and row[0] else ""

def parsear_seed_java(seed_str: str) -> int:
    s = str(seed_str).strip()
    try:
        val = int(s)
        # Convertir a entero con signo de 64 bits estilo Java long
        val = ((val + (1 << 63)) % (1 << 64)) - (1 << 63)
        return val
    except ValueError:
        # String.hashCode() oficial de Java (32-bit signed)
        h = 0
        for ch in s:
            h = (31 * h + ord(ch)) & 0xFFFFFFFF
        if h >= 0x80000000:
            h -= 0x100000000
        return h

def _java_random_next_int(seed48: int, bound: int) -> tuple[int, int]:
    MULT = 0x5DEECE66D
    ADD = 0xB
    MASK = (1 << 48) - 1
    if (bound & -bound) == bound:
        seed48 = (seed48 * MULT + ADD) & MASK
        bits = seed48 >> 17
        return (bound * bits) >> 31, seed48
    while True:
        seed48 = (seed48 * MULT + ADD) & MASK
        bits = seed48 >> 17
        val = bits % bound
        if bits - val + (bound - 1) >= 0:
            return val, seed48

def calcular_slime_chunk_offline(seed_str: str, x: int, z: int, radio_chunks: int = 16) -> dict:
    seed = parsear_seed_java(seed_str)
    cx0, cz0 = int(x) >> 4, int(z) >> 4
    mejor = None
    for r in range(0, radio_chunks + 1):
        for dx in range(-r, r + 1):
            for dz in range(-r, r + 1):
                if abs(dx) != r and abs(dz) != r:
                    continue
                cx, cz = cx0 + dx, cz0 + dz
                # LCG oficial de Minecraft Java para Slime Chunks
                rnd_seed = (
                    seed
                    + (cx * cx * 0x4C1906)
                    + (cx * 0x5AC0DB)
                    + (cz * cz) * 0x4307A7
                    + (cz * 0x5F24F)
                    ^ 0x3AD8025F
                )
                s48 = (rnd_seed ^ 0x5DEECE66D) & ((1 << 48) - 1)
                val, _ = _java_random_next_int(s48, 10)
                if val == 0:
                    bx, bz = cx * 16 + 8, cz * 16 + 8
                    dist = int(((bx - x) ** 2 + (bz - z) ** 2) ** 0.5)
                    if mejor is None or dist < mejor[0]:
                        mejor = (dist, cx, cz, bx, bz)
        if mejor is not None:
            break
    if mejor is None:
        return {"encontrado": False}
    dist, cx, cz, bx, bz = mejor
    return {
        "encontrado": True,
        "chunk_x": cx, "chunk_z": cz,
        "bloque_x": bx, "bloque_z": bz,
        "distancia": dist
    }

# Salts y espaciados oficiales de estructuras en Java Edition (1.20 - 1.21+)
ESTRUCTURAS_OFFLINE_CFG = {
    "village": (34, 8, 10387312, "Aldea"),
    "pillager_outpost": (32, 8, 165745296, "Puesto de Saqueadores"),
    "desert_pyramid": (32, 8, 14357617, "Templo del Desierto"),
    "jungle_temple": (32, 8, 14357619, "Templo de la Jungla"),
    "swamp_hut": (32, 8, 14357620, "Caba?a de Bruja"),
    "igloo": (32, 8, 14357618, "Igl?"),
    "ancient_city": (24, 8, 20083232, "Ancient City (Deep Dark)"),
    "trial_chambers": (34, 12, 94251327, "Trial Chambers"),
    "monument": (32, 5, 10387313, "Monumento Oce?nico"),
    "mansion": (80, 20, 10387319, "Mansi?n del Bosque"),
    "fortress": (27, 4, 30084232, "Fortaleza del Nether (Nether)"),
    "bastion_remnant": (27, 4, 30084232, "Basti?n en Ruinas (Nether)"),
    "ruined_portal": (40, 15, 34222645, "Portal en Ruinas"),
    "shipwreck": (24, 4, 165745295, "Naufragio"),
    "trail_ruins": (34, 8, 83469867, "Ruinas de Sendero (Trail Ruins)"),
    "end_city": (20, 11, 10387313, "Ciudad del End (End City - Dimensi?n End)"),
    "ocean_ruin_warm": (20, 8, 14357621, "Ruinas Oce?nicas"),
}


def _java_random_next_double(seed48: int) -> tuple[float, int]:
    MULT = 0x5DEECE66D
    ADD = 0xB
    MASK = (1 << 48) - 1
    seed48 = (seed48 * MULT + ADD) & MASK
    high = seed48 >> 22  # next(26)
    seed48 = (seed48 * MULT + ADD) & MASK
    low = seed48 >> 21   # next(27)
    val = ((high << 27) + low) / float(1 << 53)
    return val, seed48

def calcular_strongholds_offline(seed_str: str, x: int = 0, z: int = 0) -> dict:
    """Calcula los 128 Strongholds distribuidos en los 8 anillos concentricos de Java Edition."""
    seed = parsear_seed_java(seed_str)
    MULT = 0x5DEECE66D
    MASK = (1 << 48) - 1
    s48 = (seed ^ MULT) & MASK

    distance = 32
    total = 128
    angulo, s48 = _java_random_next_double(s48)
    angulo *= math.pi * 2.0

    en_anillo = 0
    anillo = 0
    cantidad_anillo = 3
    strongholds = []

    for i in range(total):
        r_dbl, s48 = _java_random_next_double(s48)
        dist_chunks = (4 * distance + distance * anillo * 6) + (r_dbl - 0.5) * distance * 2.5
        cx = int(math.floor(math.cos(angulo) * dist_chunks + 0.5))
        cz = int(math.floor(math.sin(angulo) * dist_chunks + 0.5))
        # Coordenada de la escalera de inicio del Stronghold en el chunk ((cx << 4) + 4, (cz << 4) + 4)
        bx = (cx << 4) + 4
        bz = (cz << 4) + 4
        dist_jug = int(((bx - int(x)) ** 2 + (bz - int(z)) ** 2) ** 0.5)
        strongholds.append({
            "indice": i + 1,
            "anillo": anillo + 1,
            "chunk_x": cx,
            "chunk_z": cz,
            "bloque_x": bx,
            "bloque_z": bz,
            "distancia": dist_jug,
        })

        angulo += (math.pi * 2.0) / cantidad_anillo
        en_anillo += 1
        if en_anillo == cantidad_anillo:
            anillo += 1
            en_anillo = 0
            cantidad_anillo += 2 * cantidad_anillo // (anillo + 1)
            cantidad_anillo = min(cantidad_anillo, total - i)
            jitter_ang, s48 = _java_random_next_double(s48)
            angulo += jitter_ang * math.pi * 2.0

    mas_cercano = min(strongholds, key=lambda s: s["distancia"])
    anillo_1 = [s for s in strongholds if s["anillo"] == 1]
    return {
        "mas_cercano": mas_cercano,
        "anillo_1": anillo_1,
        "total": len(strongholds),
    }


def calcular_tesoro_enterrado_offline(seed_str: str, x: int, z: int, radio_chunks: int = 32) -> dict:
    """Busca el chunk candidato mas cercano para Tesoro Enterrado (X = cx*16 + 9, Z = cz*16 + 9)."""
    seed = parsear_seed_java(seed_str)
    cx0, cz0 = int(x) >> 4, int(z) >> 4
    MULT = 0x5DEECE66D
    ADD = 0xB
    MASK = (1 << 48) - 1
    SALT_TREASURE = 10387320
    mejor = None

    for r in range(0, radio_chunks + 1):
        for dx in range(-r, r + 1):
            for dz in range(-r, r + 1):
                if abs(dx) != r and abs(dz) != r:
                    continue
                cx, cz = cx0 + dx, cz0 + dz
                reg_seed = (cx * 341873128712 + cz * 132897987541 + seed + SALT_TREASURE)
                s48 = (reg_seed ^ MULT) & MASK
                s48 = (s48 * MULT + ADD) & MASK
                next_float = (s48 >> 24) / float(1 << 24)
                if next_float < 0.01:
                    bx, bz = cx * 16 + 9, cz * 16 + 9
                    dist = int(((bx - int(x)) ** 2 + (bz - int(z)) ** 2) ** 0.5)
                    if mejor is None or dist < mejor[0]:
                        mejor = (dist, cx, cz, bx, bz)
        if mejor is not None:
            break

    if mejor is None:
        return {"encontrado": False}
    dist, cx, cz, bx, bz = mejor
    return {
        "encontrado": True,
        "chunk_x": cx, "chunk_z": cz,
        "bloque_x": bx, "bloque_z": bz,
        "distancia": dist,
    }

def buscar_estructura_offline(seed_str: str, estructura_id: str, x: int, z: int) -> str:
    if not seed_str:
        return "?? Ingresa la semilla del mundo en el Radar para usar Chunk Base Offline."
    clave = estructura_id.replace("minecraft:", "").lstrip("#").strip().lower()
    if clave in ("slime", "slime_chunk"):
        res = calcular_slime_chunk_offline(seed_str, int(x), int(z))
        if not res["encontrado"]:
            return "No se hallaron Slime Chunks en un radio de 16 chunks."
        dist, rumbo = calcular_direccion(int(x), int(z), res["bloque_x"], res["bloque_z"])
        return (
            f"?? Chunk Base Offline [Slime Chunk]: Chunk ({res['chunk_x']}, {res['chunk_z']}) "
            f"-> Centro X={res['bloque_x']}, Y<40, Z={res['bloque_z']} | Distancia: {dist} bloques ({rumbo})."
        )
    if clave in ("stronghold", "strongholds", "portal_end", "end_portal", "portal_del_end"):
        datos_sh = calcular_strongholds_offline(seed_str, int(x), int(z))
        mc = datos_sh["mas_cercano"]
        dist, rumbo = calcular_direccion(int(x), int(z), mc["bloque_x"], mc["bloque_z"])
        resumen_a1 = " | ".join(
            f"#{s['indice']} (X={s['bloque_x']}, Z={s['bloque_z']})" for s in datos_sh["anillo_1"]
        )
        return (
            f"??? Chunk Base Offline [Stronghold - Anillo {mc['anillo']}/8]: "
            f"M?s cercano en X={mc['bloque_x']}, Z={mc['bloque_z']} (Chunk {mc['chunk_x']}, {mc['chunk_z']}) "
            f"| Distancia: {dist} bloques hacia el {rumbo} (?112 bloques por ajuste de bioma). "
            f"Anillo 1 completo: {resumen_a1}."
        )

    if clave in ("buried_treasure", "tesoro", "tesoro_enterrado", "treasure"):
        res_t = calcular_tesoro_enterrado_offline(seed_str, int(x), int(z))
        if not res_t["encontrado"]:
            return "No se hallaron candidatos de Tesoro Enterrado en un radio de 32 chunks."
        dist, rumbo = calcular_direccion(int(x), int(z), res_t["bloque_x"], res_t["bloque_z"])
        return (
            f"?? Chunk Base Offline [Tesoro Enterrado]: Chunk ({res_t['chunk_x']}, {res_t['chunk_z']}) "
            f"-> Cofre exacto en X={res_t['bloque_x']}, Z={res_t['bloque_z']} (si el chunk es bioma Playa) "
            f"| Distancia: {dist} bloques hacia el {rumbo}."
        )

    if clave not in ESTRUCTURAS_OFFLINE_CFG:
        return f"?? Estructura '{clave}' no soportada en c?lculo offline. Prueba con Aldea, Ancient City, Trial Chambers, Templo, Monumento o Slime Chunk."

    spacing, separation, salt, nombre_es = ESTRUCTURAS_OFFLINE_CFG[clave]
    seed = parsear_seed_java(seed_str)
    cx0, cz0 = int(x) >> 4, int(z) >> 4
    rx0, rz0 = cx0 // spacing, cz0 // spacing
    mejor = None
    MULT = 0x5DEECE66D
    ADD = 0xB
    MASK = (1 << 48) - 1

    for drx in range(-4, 5):
        for drz in range(-4, 5):
            rx, rz = rx0 + drx, rz0 + drz
            reg_seed = (rx * 341873128712 + rz * 132897987541 + seed + salt)
            s48 = (reg_seed ^ MULT) & MASK
            ox, s48 = _java_random_next_int(s48, spacing - separation)
            oz, s48 = _java_random_next_int(s48, spacing - separation)
            scx = rx * spacing + ox
            scz = rz * spacing + oz
            bx, bz = scx * 16 + 8, scz * 16 + 8
            dist = int(((bx - int(x)) ** 2 + (bz - int(z)) ** 2) ** 0.5)
            if mejor is None or dist < mejor[0]:
                mejor = (dist, bx, bz)

    dist, bx, bz = mejor
    _, rumbo = calcular_direccion(int(x), int(z), bx, bz)
    return (
        f"?? Chunk Base Offline [{nombre_es}]: Candidato en X={bx}, Z={bz} "
        f"| Distancia: {dist} bloques hacia el {rumbo} (verificado por semilla {seed_str})."
    )

