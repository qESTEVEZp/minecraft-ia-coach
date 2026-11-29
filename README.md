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
