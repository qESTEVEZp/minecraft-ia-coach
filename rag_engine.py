import math
import re
from pathlib import Path

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None


class MotorRAG:
    def __init__(self, carpeta_docs="docs_rag", chunk_size=550, overlap=100):
        self.carpeta_docs = Path(carpeta_docs)
        self.carpeta_docs.mkdir(parents=True, exist_ok=True)
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.chunks = []
        self.idf = {}
        self.indexar()

    def _tokenizar(self, texto):
        return re.findall(r"[a-z0-9áéíóúñü]+", texto.lower())

    def _leer_archivo(self, ruta):
        ext = ruta.suffix.lower()
        if ext in (".txt", ".md"):
            return ruta.read_text(encoding="utf-8", errors="replace")
        if ext == ".pdf" and PdfReader is not None:
            reader = PdfReader(str(ruta))
            return "\n".join(page.extract_text() or "" for page in reader.pages)
        return ""

    def _fragmentar(self, texto, fuente):
        texto = re.sub(r"\s+", " ", texto).strip()
        if not texto:
            return []
        salida = []
        paso = max(1, self.chunk_size - self.overlap)
        for i in range(0, len(texto), paso):
            trozo = texto[i : i + self.chunk_size].strip()
            if len(trozo) >= 40:
                tokens = self._tokenizar(trozo)
                salida.append({
                    "fuente": fuente,
                    "indice": len(salida) + 1,
                    "texto": trozo,
                    "tokens": tokens,
                })
        return salida

    def indexar(self):
        self.chunks = []
        for ruta in sorted(self.carpeta_docs.iterdir()):
            if ruta.is_file() and ruta.suffix.lower() in (".txt", ".md", ".pdf"):
                contenido = self._leer_archivo(ruta)
                self.chunks.extend(self._fragmentar(contenido, ruta.name))

        n_docs = len(self.chunks)
        df = {}
        for ch in self.chunks:
            for tok in set(ch["tokens"]):
                df[tok] = df.get(tok, 0) + 1
        self.idf = {
            tok: math.log((n_docs + 1) / (freq + 1)) + 1.0
            for tok, freq in df.items()
        }
        return len(self.chunks)

    def buscar(self, consulta, top_k=3):
        if not self.chunks:
            self.indexar()
        q_tokens = self._tokenizar(consulta)
        if not q_tokens or not self.chunks:
            return []

        resultados = []
        for ch in self.chunks:
            if not ch["tokens"]:
                continue
            tf_counts = {}
            for tok in ch["tokens"]:
                tf_counts[tok] = tf_counts.get(tok, 0) + 1
            total = len(ch["tokens"])
            score = 0.0
            for q in q_tokens:
                if q in tf_counts:
                    tf = tf_counts[q] / total
                    score += tf * self.idf.get(q, 1.0)
            if score > 0:
                resultados.append((score, ch))

        resultados.sort(key=lambda x: x[0], reverse=True)
        return [
            {
                "fuente": ch["fuente"],
                "fragmento": ch["indice"],
                "score": round(score, 4),
                "texto": ch["texto"],
            }
            for score, ch in resultados[:top_k]
        ]
