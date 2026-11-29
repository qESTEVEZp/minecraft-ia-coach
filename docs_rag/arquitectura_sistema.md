# Arquitectura y Auditoría del Sistema Minecraft IA Coach

## Componentes Principales
1. Motor Determinista (minecraft_ai_coach.py): ejecuta algoritmos matemáticos exactos de Minecraft Java Edition (LCG de 48 bits, cálculo de Strongholds en 8 anillos, Slime Chunks y regiones de estructuras) sin depender de probabilidad generativa.
2. Motor RAG (rag_engine.py): indexa documentos locales en formato Markdown, TXT y PDF desde la carpeta docs_rag, recupera los fragmentos relevantes mediante puntuación TF-IDF y entrega contexto verificado con citación de fuente.
3. Interfaz Web y Enrutador (web_coach.py): prioriza cálculos deterministas para semillas y coordenadas, combina recuperación documental RAG y permite alternar entre Modo Offline y Modo Online.
