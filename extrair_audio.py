from __future__ import annotations

import queue
import re
import shutil
import subprocess
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlparse


FORMATS = {
    "MP3":  {"extension": ".mp3",  "codec": "libmp3lame", "yt_format": "mp3"},
    "M4A":  {"extension": ".m4a",  "codec": "aac",        "yt_format": "m4a"},
    "WAV":  {"extension": ".wav",  "codec": "pcm_s16le",  "yt_format": "wav"},
    "OPUS": {"extension": ".opus", "codec": "libopus",    "yt_format": "opus"},
    "Melhor (sem reencode)": {
        "extension": ".bestaudio",   # yt-dlp escolhe a extensão real
        "codec": None,
        "yt_format": "best",
    },
}

QUALITY_OPTIONS = {
    "Melhor": "0",
    "Alta (≈192k)": "2",
    "Média (≈128k)": "5",
    "Baixa (≈64k)": "9",
}


def is_url(text: str) -> bool:
    try:
        result = urlparse(text.strip())
        return result.scheme in ("http", "https") and bool(result.netloc)
    except Exception:
        return False


def build_ffmpeg_command(
    input_path: Path,
    output_path: Path,
    audio_format: str,
    quality_key: str,
    ffmpeg: str = "ffmpeg",
) -> list[str]:
    settings = FORMATS.get(audio_format)
    if settings is None or settings["codec"] is None:
        raise ValueError("Formato inválido para arquivo local.")

    # Mapeia qualidade para bitrate aproximado
    bitrate_map = {
        "Melhor": "320k",
        "Alta (≈192k)": "192k",
        "Média (≈128k)": "128k",
        "Baixa (≈64k)": "64k",
    }
    bitrate = bitrate_map.get(quality_key, "192k")

    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(input_path),
        "-map", "0:a:0",
        "-vn",
        "-c:a", settings["codec"],
    ]
    if settings["codec"] != "pcm_s16le":  # WAV não usa bitrate
        command.extend(["-b:a", bitrate])
    command.append(str(output_path))
    return command


def build_ytdlp_command(
    url: str,
    output_path: Path,
    audio_format: str,
    quality_key: str,
    download_playlist: bool,
    ytdlp: str = "yt-dlp",
) -> list[str]:
    settings = FORMATS.get(audio_format)
    if settings is None:
        raise ValueError(f"Formato não suportado: {audio_format}")

    quality = QUALITY_OPTIONS.get(quality_key, "0")

    # Template de saída
    if download_playlist:
        # pasta + título do vídeo
        out_template = str(output_path.parent / "%(playlist_index)s - %(title)s.%(ext)s")
    else:
        # arquivo único (sem extensão, yt-dlp coloca)
        out_template = str(output_path.with_suffix("")) + ".%(ext)s"

    command = [
        ytdlp,
        "--newline",                 # facilita parse de progresso
        "-x",                        # extrair áudio
        "--audio-quality", quality,
        "-o", out_template,
        "--no-mtime",
        "--progress",
    ]

    if not download_playlist:
        command.append("--no-playlist")

    # Formato de áudio
    if settings["yt_format"] == "best":
        # melhor áudio disponível, sem forçar conversão
        command.extend(["-f", "bestaudio/best"])
    else:
        command.extend(["--audio-format", settings["yt_format"]])

    command.append(url)
    return command


class AudioExtractorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Extrator de áudio (local + links)")
        self.root.minsize(680, 420)
        self.root.columnconfigure(0, weight=1)

        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar()
        self.format_var = tk.StringVar(value="MP3")
        self.quality_var = tk.StringVar(value="Alta (≈192k)")
        self.playlist_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="Selecione um arquivo ou cole um link.")
        self.progress_var = tk.DoubleVar(value=0.0)

        self.result_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._stop_requested = False

        # ---------- Layout ----------
        frame = ttk.Frame(root, padding=16)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(1, weight=1)

        # Entrada
        ttk.Label(frame, text="Arquivo ou link:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=6)
        ttk.Entry(frame, textvariable=self.input_var).grid(row=0, column=1, sticky="ew", pady=6)

        btn_in = ttk.Frame(frame)
        btn_in.grid(row=0, column=2, padx=(8, 0), pady=6)
        ttk.Button(btn_in, text="Arquivo...", command=self._browse_input).pack(side="left")
        ttk.Button(btn_in, text="Colar", command=self._paste_clipboard).pack(side="left", padx=(4, 0))

        # Formato
        ttk.Label(frame, text="Formato:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=6)
        format_box = ttk.Combobox(
            frame,
            textvariable=self.format_var,
            values=tuple(FORMATS.keys()),
            state="readonly",
            width=22,
        )
        format_box.grid(row=1, column=1, sticky="w", pady=6)
        self.format_var.trace_add("write", self._on_format_changed)

        # Qualidade
        ttk.Label(frame, text="Qualidade:").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=6)
        quality_box = ttk.Combobox(
            frame,
            textvariable=self.quality_var,
            values=tuple(QUALITY_OPTIONS.keys()),
            state="readonly",
            width=18,
        )
        quality_box.grid(row=2, column=1, sticky="w", pady=6)

        # Playlist
        ttk.Checkbutton(
            frame,
            text="Baixar playlist completa (quando o link for de playlist)",
            variable=self.playlist_var,
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=(4, 2))

        # Destino
        ttk.Label(frame, text="Salvar em:").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=6)
        ttk.Entry(frame, textvariable=self.output_var, state="readonly").grid(row=4, column=1, sticky="ew", pady=6)
        ttk.Button(frame, text="Escolher...", command=self._browse_output).grid(row=4, column=2, padx=(8, 0), pady=6)

        # Aviso
        ttk.Label(
            frame,
            text="Use apenas conteúdos que você tem direito de baixar/converter.\n"
                 "Para links é necessário ter yt-dlp e FFmpeg instalados.",
            wraplength=620,
            foreground="#555",
        ).grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 4))

        # Progresso
        self.progress = ttk.Progressbar(
            frame, variable=self.progress_var, maximum=100, mode="determinate"
        )
        self.progress.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(8, 2))

        self.status_label = ttk.Label(frame, textvariable=self.status_var, wraplength=620)
        self.status_label.grid(row=7, column=0, columnspan=3, sticky="w", pady=4)

        # Botões
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=8, column=0, columnspan=3, pady=(14, 0))

        self.process_button = ttk.Button(
            btn_frame, text="Extrair áudio", command=self._start_conversion, width=18
        )
        self.process_button.pack(side="left", padx=4)

        self.cancel_button = ttk.Button(
            btn_frame, text="Cancelar", command=self._request_cancel, state="disabled", width=12
        )
        self.cancel_button.pack(side="left", padx=4)

        self.input_var.trace_add("write", self._on_input_changed)

    # ------------------------------------------------------------------
    # Helpers de UI
    # ------------------------------------------------------------------
    def _paste_clipboard(self) -> None:
        try:
            text = self.root.clipboard_get().strip()
            if text:
                self.input_var.set(text)
        except tk.TclError:
            messagebox.showwarning("Área de transferência", "Nada para colar.")

    def _on_input_changed(self, *_args: object) -> None:
        value = self.input_var.get().strip()
        if not value or not is_url(value):
            return
        if self.output_var.get():
            return

        try:
            path = urlparse(value).path
            name = Path(path).stem or "audio"
            name = re.sub(r'[\\/*?:"<>|]', "_", name)[:70]
        except Exception:
            name = "audio_from_link"

        ext = FORMATS[self.format_var.get()]["extension"]
        if ext == ".bestaudio":
            ext = ""  # yt-dlp decide
        suggested = Path.home() / f"{name}{ext}"
        self.output_var.set(str(suggested))
        self.status_var.set("Link detectado. Pronto para extrair.")

    def _on_format_changed(self, *_args: object) -> None:
        current = self.output_var.get()
        if not current:
            return
        fmt = self.format_var.get()
        ext = FORMATS[fmt]["extension"]
        if ext == ".bestaudio":
            # remove extensão forçada
            p = Path(current)
            self.output_var.set(str(p.with_suffix("")))
        else:
            self.output_var.set(str(Path(current).with_suffix(ext)))

    def _browse_input(self) -> None:
        selected = filedialog.askopenfilename(
            title="Selecione um arquivo de vídeo local",
            filetypes=[
                ("Vídeos", "*.mp4 *.mkv *.webm *.mov *.avi *.m4v"),
                ("Todos", "*.*"),
            ],
        )
        if not selected:
            return
        source = Path(selected)
        self.input_var.set(str(source))
        if not self.output_var.get():
            ext = FORMATS[self.format_var.get()]["extension"]
            if ext == ".bestaudio":
                ext = ".m4a"  # fallback razoável
            self.output_var.set(str(source.with_name(f"{source.stem}_audio{ext}")))
        self.status_var.set("Arquivo local selecionado.")

    def _browse_output(self) -> None:
        source_text = self.input_var.get().strip()
        is_link = is_url(source_text)
        source = Path(source_text) if source_text and not is_link else None
        current = Path(self.output_var.get()) if self.output_var.get() else None

        initial_dir = (
            str(source.parent) if source and source.parent.exists() else str(Path.home())
        )
        fmt = self.format_var.get()
        ext = FORMATS[fmt]["extension"]
        if ext == ".bestaudio":
            ext = ""

        initial_file = current.name if current else f"audio{ext}"

        selected = filedialog.asksaveasfilename(
            title="Salvar áudio como" if not self.playlist_var.get() else "Escolher pasta base / nome",
            initialdir=initial_dir,
            initialfile=initial_file,
            defaultextension=ext or None,
            filetypes=[(fmt, f"*{ext}")] if ext else [("Todos", "*.*")],
        )
        if selected:
            if ext and not self.playlist_var.get():
                self.output_var.set(str(Path(selected).with_suffix(ext)))
            else:
                self.output_var.set(selected)

    # ------------------------------------------------------------------
    # Conversão
    # ------------------------------------------------------------------
    def _request_cancel(self) -> None:
        self._stop_requested = True
        self.status_var.set("Cancelando...")

    def _start_conversion(self) -> None:
        source = self.input_var.get().strip()
        output_text = self.output_var.get().strip()

        if not source:
            messagebox.showerror("Entrada ausente", "Informe um arquivo ou um link.")
            return
        if not output_text:
            messagebox.showerror("Destino ausente", "Escolha onde salvar.")
            return

        output_path = Path(output_text)
        is_link = is_url(source)
        download_playlist = self.playlist_var.get() and is_link

        # Verificações de ferramentas
        if is_link:
            if shutil.which("yt-dlp") is None:
                messagebox.showerror(
                    "yt-dlp não encontrado",
                    "Instale com:\n\npip install -U yt-dlp\n\n"
                    "Ou baixe o executável em https://github.com/yt-dlp/yt-dlp",
                )
                return
            if shutil.which("ffmpeg") is None:
                messagebox.showwarning(
                    "FFmpeg recomendado",
                    "O yt-dlp funciona melhor com FFmpeg instalado.",
                )
        else:
            if not Path(source).is_file():
                messagebox.showerror("Arquivo inválido", "Caminho não é um arquivo válido.")
                return
            if shutil.which("ffmpeg") is None:
                messagebox.showerror(
                    "FFmpeg não encontrado",
                    "Instale o FFmpeg e deixe-o no PATH.",
                )
                return

        # Confirmação de sobrescrita (só arquivo único)
        if not download_playlist and output_path.exists():
            if not messagebox.askyesno(
                "Confirmar",
                f"O arquivo '{output_path.name}' já existe. Substituir?",
            ):
                return

        # Monta comando
        try:
            if is_link:
                command = build_ytdlp_command(
                    source,
                    output_path,
                    self.format_var.get(),
                    self.quality_var.get(),
                    download_playlist,
                )
            else:
                if self.format_var.get() == "Melhor (sem reencode)":
                    messagebox.showerror(
                        "Formato inválido",
                        "A opção 'Melhor (sem reencode)' só funciona com links.\n"
                        "Escolha MP3, M4A, WAV ou OPUS para arquivos locais.",
                    )
                    return
                command = build_ffmpeg_command(
                    Path(source),
                    output_path,
                    self.format_var.get(),
                    self.quality_var.get(),
                )
        except ValueError as exc:
            messagebox.showerror("Erro", str(exc))
            return

        # UI em modo processamento
        self._stop_requested = False
        self.process_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.progress_var.set(0)
        self.progress.configure(mode="determinate" if is_link else "indeterminate")
        if not is_link:
            self.progress.start(15)

        self.status_var.set("Iniciando...")
        threading.Thread(
            target=self._run_process,
            args=(command, is_link, output_path, download_playlist),
            daemon=True,
        ).start()
        self.root.after(80, self._check_queue)

    def _run_process(
        self,
        command: list[str],
        is_link: bool,
        expected_output: Path,
        is_playlist: bool,
    ) -> None:
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                universal_newlines=True,
            )
        except OSError as exc:
            self.result_queue.put(("error", str(exc)))
            return

        percent_re = re.compile(r"(\d{1,3}(?:\.\d+)?)%")

        try:
            assert process.stdout is not None
            for line in process.stdout:
                if self._stop_requested:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                    self.result_queue.put(("cancelled", None))
                    return

                line = line.strip()
                if not line:
                    continue

                # Progresso yt-dlp
                if is_link:
                    m = percent_re.search(line)
                    if m:
                        try:
                            pct = float(m.group(1))
                            self.result_queue.put(("progress", pct))
                        except ValueError:
                            pass
                    # Mensagens úteis
                    if "[download]" in line or "[ExtractAudio]" in line or "Destination" in line:
                        self.result_queue.put(("status", line[:120]))

            process.wait()
        except Exception as exc:
            self.result_queue.put(("error", str(exc)))
            return

        if process.returncode == 0:
            self.result_queue.put(("done", "Áudio extraído com sucesso."))
        else:
            self.result_queue.put(("error", f"Processo terminou com código {process.returncode}."))

    def _check_queue(self) -> None:
        try:
            while True:
                kind, data = self.result_queue.get_nowait()

                if kind == "progress":
                    self.progress_var.set(min(100.0, float(data)))
                elif kind == "status":
                    self.status_var.set(str(data))
                elif kind == "done":
                    self._finish_ui(True, str(data))
                    return
                elif kind == "error":
                    self._finish_ui(False, str(data))
                    return
                elif kind == "cancelled":
                    self._finish_ui(False, "Operação cancelada pelo usuário.")
                    return
        except queue.Empty:
            pass

        self.root.after(80, self._check_queue)

    def _finish_ui(self, success: bool, message: str) -> None:
        self.progress.stop()
        self.progress.configure(mode="determinate")
        if success:
            self.progress_var.set(100)
        self.process_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self.status_var.set(message)

        if success:
            messagebox.showinfo("Concluído", message)
        else:
            messagebox.showerror("Falha", message)


def main() -> None:
    root = tk.Tk()
    AudioExtractorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()