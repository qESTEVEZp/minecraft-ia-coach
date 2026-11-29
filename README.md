# Minecraft IA Coach

Asistente local para **Minecraft Java Edition** con calculos deterministas en Python, persistencia en SQLite, interfaz web y LLM local via **Ollama**.

## Arquitectura interna
- **Motor determinista (minecraft_ai_coach.py):** calculos por semilla de *Strongholds* (8 anillos), *Slime Chunks* y estructuras (aldeas, fortalezas, bastiones, *Ancient Cities*, *Trial Chambers*, naufragios, *End Cities*, *Trail Ruins* y tesoros enterrados), mas persistencia en SQLite.
- **Servidor y UI (web_coach.py):** inicia en **Modo Offline** por defecto, incluye enrutamiento de intenciones en /api/chat (captura de semilla y calculo de estructuras sin llamar al LLM cuando aplica), alternancia **Offline/Online**, modos **Copiloto discreto / Guia extrema** y **Crafteo Visual**.
- **LLM local (Ollama):** atiende consultas conversacionales y guias en local.

## Ejecucion
1. Tener **Python 3.10+** y **Ollama** con un modelo local descargado.
2. Ejecutar python web_coach.py dentro de la carpeta del proyecto.
3. Abrir la URL local en el navegador y recargar con Ctrl + F5.

## Respaldo offline con SQLite y `docs_rag/`

Cuando no hay un servidor LLM externo activo (como Ollama o una API remota), ni un cliente de Minecraft o conexi?n RCON en ejecuci?n, el sistema opera en **modo offline** combinando datos locales y documentos de referencia:

* **Base de datos SQLite local:** Consulta tablas como `items` y `recetas` (creando tablas base si el entorno inicia vac?o) y registra consultas en `historial_offline` sin lanzar errores por tablas ausentes.
* **Recuperaci?n documental (`docs_rag/`):** Busca fragmentos relevantes en archivos locales (como `arquitectura_sistema.md` y `guia_supervivencia_java.md`) para fundamentar respuestas sin acceso a internet.
* **Interfaz web local (`web_coach.py`):** Sirve la aplicaci?n en `http://localhost:8080` con salida de consola segura en UTF-8 en Windows e ?conos de respaldo cuando no hay `.jar` del cliente.
