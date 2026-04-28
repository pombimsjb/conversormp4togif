from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional
from tkinter import BooleanVar, IntVar, StringVar, Tk, ttk, filedialog, messagebox


def _find_ffmpeg() -> Optional[str]:
    env_path = os.environ.get("FFMPEG_PATH")
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return str(p)
    p = shutil.which("ffmpeg")
    if p:
        return p

    base_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    candidates = [
        base_dir / "ffmpeg.exe",
        base_dir / "ffmpeg" / "ffmpeg.exe",
        base_dir / "bin" / "ffmpeg.exe",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def _find_gifsicle() -> Optional[str]:
    env_path = os.environ.get("GIFSICLE_PATH")
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return str(p)
    return shutil.which("gifsicle")


def _format_bytes(size: int) -> str:
    units = ["B", "KB", "MB", "GB"]
    s = float(size)
    for u in units:
        if s < 1024.0 or u == units[-1]:
            if u == "B":
                return f"{int(s)} {u}"
            return f"{s:.1f} {u}"
        s /= 1024.0
    return f"{size} B"


def _build_ffmpeg_command(
    ffmpeg: str,
    input_mp4: Path,
    output_gif: Path,
    fps: int,
    overwrite: bool,
    max_width: int,
    max_colors: int,
) -> list[str]:
    scale = ""
    if max_width > 0:
        scale = f"scale=if(gte(iw\\,{max_width})\\,{max_width}\\,iw):-1:flags=lanczos,"
    vf = (
        f"fps={fps},"
        f"{scale}"
        "split[s0][s1];"
        f"[s0]palettegen=max_colors={max_colors}:stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    )
    cmd = [ffmpeg]
    if overwrite:
        cmd.append("-y")
    else:
        cmd.append("-n")
    cmd += [
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_mp4),
        "-vf",
        vf,
        "-loop",
        "0",
        str(output_gif),
    ]
    return cmd


def _build_ffmpeg_gif_compress_command(
    ffmpeg: str,
    input_gif: Path,
    output_gif: Path,
    max_colors: int,
    fps: Optional[int] = None,
    scale_factor: float = 1.0,
) -> list[str]:
    fps_part = f"fps={fps}," if fps else ""
    scale_part = ""
    if scale_factor and scale_factor < 1.0:
        scale_part = f"scale=trunc(iw*{scale_factor}):-1:flags=lanczos,"
    filter_complex = (
        f"{fps_part}"
        f"{scale_part}"
        "split[s0][s1];"
        f"[s0]palettegen=max_colors={max_colors}:stats_mode=diff[p];"
        "[s1][p]paletteuse=dither=bayer:bayer_scale=5"
    )
    return [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_gif),
        "-filter_complex",
        filter_complex,
        "-loop",
        "0",
        str(output_gif),
    ]


def _compress_gif_with_gifsicle(gifsicle: str, gif: Path) -> tuple[bool, str, int, int]:
    before = gif.stat().st_size if gif.exists() else 0
    tmp = gif.with_suffix(gif.suffix + ".opt")
    cmd = [gifsicle, "-O3", "--no-warnings", "-o", str(tmp), str(gif)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not tmp.exists():
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
        err = (r.stderr or "").strip()
        return False, (err or f"gifsicle retornou código {r.returncode}"), before, before

    after_tmp = tmp.stat().st_size
    try:
        if after_tmp <= before or before == 0:
            os.replace(tmp, gif)
            after = gif.stat().st_size if gif.exists() else after_tmp
        else:
            tmp.unlink()
            after = before
    except Exception as e:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return False, f"Falha ao substituir arquivo: {e}", before, before

    return True, "OK", before, after


def _compress_gif_with_ffmpeg(ffmpeg: str, gif: Path, max_colors: int) -> tuple[bool, str, int, int]:
    before = gif.stat().st_size if gif.exists() else 0
    tmp = gif.with_name(gif.stem + ".tmp.gif")
    cmd = _build_ffmpeg_gif_compress_command(ffmpeg, gif, tmp, max_colors=max_colors)
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 or not tmp.exists():
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass
        err = (r.stderr or "").strip()
        return False, (err or f"FFmpeg retornou código {r.returncode}"), before, before

    after_tmp = tmp.stat().st_size
    try:
        if after_tmp <= before or before == 0:
            os.replace(tmp, gif)
            after = gif.stat().st_size if gif.exists() else after_tmp
        else:
            tmp.unlink()
            after = before
    except Exception as e:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return False, f"Falha ao substituir arquivo: {e}", before, before

    return True, "OK", before, after


def _shrink_gif_to_target(
    ffmpeg: str,
    gif: Path,
    target_bytes: int,
    base_fps: int,
    log_put: Optional[callable] = None,
) -> tuple[bool, str]:
    if not gif.exists():
        return False, "Arquivo não encontrado"
    try:
        current = gif.stat().st_size
    except Exception as e:
        return False, str(e)

    if current <= target_bytes:
        return True, "OK"

    attempts: list[tuple[int, float, int]] = [
        (128, 1.0, max(1, base_fps)),
        (96, 1.0, max(1, min(base_fps, 10))),
        (64, 1.0, max(1, min(base_fps, 8))),
        (64, 0.85, max(1, min(base_fps, 8))),
        (48, 0.85, 8),
        (48, 0.70, 8),
        (32, 0.70, 6),
        (32, 0.60, 6),
        (24, 0.60, 5),
    ]

    for max_colors, scale_factor, fps in attempts:
        if not gif.exists():
            return False, "Arquivo não encontrado"
        before = gif.stat().st_size
        if before <= target_bytes:
            return True, "OK"

        tmp = gif.with_name(gif.stem + ".tmp.gif")
        cmd = _build_ffmpeg_gif_compress_command(
            ffmpeg,
            gif,
            tmp,
            max_colors=max_colors,
            fps=fps,
            scale_factor=scale_factor,
        )
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0 or not tmp.exists():
            err = (r.stderr or "").strip()
            return False, (err or f"FFmpeg retornou código {r.returncode}")

        after_tmp = tmp.stat().st_size
        applied = False
        try:
            if after_tmp < before:
                os.replace(tmp, gif)
                applied = True
            else:
                tmp.unlink()
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass
            return False, "Falha ao substituir arquivo"

        after = gif.stat().st_size if gif.exists() else after_tmp
        if log_put and applied:
            delta = before - after
            pct = (delta / before) * 100.0 if before else 0.0
            log_put(
                f"Ajuste para reduzir tamanho: cores={max_colors} | escala={scale_factor:.2f} | fps={fps} "
                f"({ _format_bytes(before) } -> { _format_bytes(after) } | -{pct:.1f}%)"
            )

        if after <= target_bytes:
            return True, "OK"

    return False, f"Não foi possível chegar em {_format_bytes(target_bytes)} (atual: {_format_bytes(gif.stat().st_size)})"


class App(Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Conversor MP4 → GIF")
        self.minsize(760, 420)

        self.folder_var = StringVar(value="")
        self.fps_var = IntVar(value=12)
        self.max_width_var = IntVar(value=960)
        self.max_mb_var = IntVar(value=20)
        self.overwrite_var = BooleanVar(value=False)

        self._log_queue: queue.Queue[object] = queue.Queue()
        self._worker: Optional[threading.Thread] = None

        self._build_ui()
        self._poll_queue()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill="both", expand=True)

        row1 = ttk.Frame(root)
        row1.pack(fill="x")
        ttk.Label(row1, text="Pasta com MP4:").pack(side="left")
        self.folder_entry = ttk.Entry(row1, textvariable=self.folder_var)
        self.folder_entry.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.choose_btn = ttk.Button(row1, text="Selecionar…", command=self._choose_folder)
        self.choose_btn.pack(side="left")

        row2 = ttk.Frame(root)
        row2.pack(fill="x", pady=(10, 0))
        ttk.Label(row2, text="Taxa de quadros (FPS):").pack(side="left")
        self.fps_spin = ttk.Spinbox(row2, from_=1, to=60, textvariable=self.fps_var, width=6)
        self.fps_spin.pack(side="left", padx=(8, 16))
        ttk.Label(row2, text="Largura máx (px):").pack(side="left")
        self.max_width_spin = ttk.Spinbox(row2, from_=0, to=3840, textvariable=self.max_width_var, width=6)
        self.max_width_spin.pack(side="left", padx=(8, 16))
        ttk.Label(row2, text="Tamanho máx (MB):").pack(side="left")
        self.max_mb_spin = ttk.Spinbox(row2, from_=0, to=500, textvariable=self.max_mb_var, width=6)
        self.max_mb_spin.pack(side="left", padx=(8, 16))
        self.overwrite_chk = ttk.Checkbutton(row2, text="Sobrescrever GIFs existentes", variable=self.overwrite_var)
        self.overwrite_chk.pack(side="left")

        row3 = ttk.Frame(root)
        row3.pack(fill="x", pady=(12, 0))
        self.start_btn = ttk.Button(row3, text="Converter", command=self._start)
        self.start_btn.pack(side="left")
        self.progress = ttk.Progressbar(row3, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=(12, 0))

        ttk.Separator(root).pack(fill="x", pady=12)
        ttk.Label(root, text="Log:").pack(anchor="w")
        self.log = ttk.Treeview(root, columns=("msg",), show="headings", height=12)
        self.log.heading("msg", text="Mensagens")
        self.log.column("msg", width=720, stretch=True)
        self.log.pack(fill="both", expand=True)

    def _choose_folder(self) -> None:
        folder = filedialog.askdirectory(title="Selecione a pasta com vídeos MP4")
        if folder:
            self.folder_var.set(folder)

    def _append_log(self, msg: str) -> None:
        self._log_queue.put(("log", msg))

    def _poll_queue(self) -> None:
        try:
            while True:
                item = self._log_queue.get_nowait()
                if isinstance(item, tuple) and item:
                    kind = item[0]
                else:
                    kind = "log"
                    item = ("log", str(item))

                if kind == "progress":
                    i = int(item[1])
                    self.progress.configure(value=i)
                elif kind == "done":
                    conv_ok_s = str(item[1])
                    conv_failed_s = str(item[2])
                    comp_ok_s = str(item[3])
                    comp_failed_s = str(item[4])
                    out_dir = str(item[5])
                    self._set_busy(False)
                    self.progress.configure(value=float(self.progress.cget("maximum")))
                    messagebox.showinfo(
                        "Processo finalizado",
                        "Conversão MP4 → GIF\n"
                        f"Sucesso: {conv_ok_s}\nFalhas: {conv_failed_s}\n\n"
                        "Compressão GIF\n"
                        f"Sucesso: {comp_ok_s}\nFalhas: {comp_failed_s}\n\n"
                        f"Saída: {out_dir}",
                    )
                else:
                    msg = str(item[1])
                    self.log.insert("", "end", values=(msg,))
                    self.log.yview_moveto(1.0)
        except queue.Empty:
            pass
        self.after(120, self._poll_queue)

    def _set_busy(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        for w in (
            self.choose_btn,
            self.folder_entry,
            self.fps_spin,
            self.max_width_spin,
            self.max_mb_spin,
            self.overwrite_chk,
            self.start_btn,
        ):
            try:
                w.configure(state=state)
            except Exception:
                pass

    def _validate_inputs(self) -> Optional[tuple[Path, int, int, int]]:
        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showerror("Erro", "Selecione uma pasta.")
            return None
        in_dir = Path(folder)
        if not in_dir.exists() or not in_dir.is_dir():
            messagebox.showerror("Erro", "A pasta selecionada é inválida.")
            return None
        try:
            fps = int(self.fps_var.get())
        except Exception:
            messagebox.showerror("Erro", "FPS inválido.")
            return None
        if fps < 1 or fps > 60:
            messagebox.showerror("Erro", "FPS deve estar entre 1 e 60.")
            return None
        try:
            max_width = int(self.max_width_var.get())
        except Exception:
            messagebox.showerror("Erro", "Largura máxima inválida.")
            return None
        if max_width < 0 or max_width > 3840:
            messagebox.showerror("Erro", "Largura máxima deve estar entre 0 e 3840.")
            return None
        try:
            max_mb = int(self.max_mb_var.get())
        except Exception:
            messagebox.showerror("Erro", "Tamanho máximo (MB) inválido.")
            return None
        if max_mb < 0 or max_mb > 500:
            messagebox.showerror("Erro", "Tamanho máximo (MB) deve estar entre 0 e 500.")
            return None
        return in_dir, fps, max_width, max_mb

    def _start(self) -> None:
        if self._worker and self._worker.is_alive():
            return

        validated = self._validate_inputs()
        if not validated:
            return
        in_dir, fps, max_width, max_mb = validated

        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            messagebox.showerror(
                "FFmpeg não encontrado",
                "Não foi possível localizar o ffmpeg.\n\n"
                "Opções:\n"
                "1) Instale o FFmpeg e garanta que 'ffmpeg' esteja no PATH\n"
                "2) Defina a variável de ambiente FFMPEG_PATH apontando para ffmpeg.exe",
            )
            return

        mp4s = sorted([p for p in in_dir.iterdir() if p.is_file() and p.suffix.lower() == ".mp4"])
        if not mp4s:
            messagebox.showinfo("Nada a fazer", "Nenhum arquivo .mp4 foi encontrado na pasta selecionada.")
            return

        out_dir = in_dir / "gifs"
        out_dir.mkdir(parents=True, exist_ok=True)

        overwrite = bool(self.overwrite_var.get())
        self.log.delete(*self.log.get_children())
        self.progress.configure(value=0, maximum=len(mp4s) * 2)
        self._set_busy(True)
        self._append_log(f"FFmpeg: {ffmpeg}")
        self._append_log(f"Entrada: {in_dir}")
        self._append_log(f"Saída: {out_dir}")
        self._append_log(f"FPS: {fps}")
        if max_width > 0:
            self._append_log(f"Largura máx: {max_width}px")
        else:
            self._append_log("Largura máx: desativado")
        if max_mb > 0:
            self._append_log(f"Tamanho máx: {max_mb} MB")
        else:
            self._append_log("Tamanho máx: desativado")

        def work() -> None:
            progress = 0
            conv_ok = 0
            conv_failed = 0
            for i, mp4 in enumerate(mp4s, start=1):
                gif = out_dir / (mp4.stem + ".gif")
                self._append_log(f"[{i}/{len(mp4s)}] Convertendo: {mp4.name}")
                cmd = _build_ffmpeg_command(ffmpeg, mp4, gif, fps, overwrite, max_width=max_width, max_colors=128)
                try:
                    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
                except Exception as e:
                    conv_failed += 1
                    self._append_log(f"Erro ao executar FFmpeg: {e}")
                else:
                    if r.returncode == 0 and gif.exists():
                        conv_ok += 1
                        self._append_log(f"OK: {gif.name}")
                    else:
                        conv_failed += 1
                        err = (r.stderr or "").strip()
                        if err:
                            self._append_log(f"Falhou: {mp4.name} -> {err}")
                        else:
                            self._append_log(f"Falhou: {mp4.name} (código {r.returncode})")
                progress += 1
                self._log_queue.put(("progress", progress))

            gifs = [out_dir / (mp4.stem + ".gif") for mp4 in mp4s if (out_dir / (mp4.stem + ".gif")).exists()]
            self._append_log(f"Iniciando compressão de {len(gifs)} GIF(s)…")

            gifsicle = _find_gifsicle()
            max_colors = 128
            comp_ok = 0
            comp_failed = 0
            if gifsicle:
                self._append_log(f"Método de compressão: gifsicle (lossless) -> {gifsicle}")
            else:
                self._append_log(f"Método de compressão: FFmpeg (re-encode) com max_colors={max_colors}")

            for j, gif in enumerate(gifs, start=1):
                self._append_log(f"[{j}/{len(gifs)}] Comprimindo: {gif.name}")
                try:
                    if gifsicle:
                        ok, msg, before, after = _compress_gif_with_gifsicle(gifsicle, gif)
                    else:
                        ok, msg, before, after = _compress_gif_with_ffmpeg(ffmpeg, gif, max_colors=max_colors)
                except Exception as e:
                    ok = False
                    msg = str(e)
                    before = gif.stat().st_size if gif.exists() else 0
                    after = before

                if ok:
                    comp_ok += 1
                    if before > 0:
                        delta = before - after
                        pct = (delta / before) * 100.0 if before else 0.0
                        self._append_log(
                            f"OK: {gif.name} ({_format_bytes(before)} -> {_format_bytes(after)} | -{pct:.1f}%)"
                        )
                    else:
                        self._append_log(f"OK: {gif.name}")
                else:
                    comp_failed += 1
                    self._append_log(f"Falhou: {gif.name} -> {msg}")

                if max_mb > 0 and gif.exists():
                    target_bytes = max_mb * 1024 * 1024
                    current = gif.stat().st_size
                    if current > target_bytes:
                        self._append_log(
                            f"Tamanho acima do máximo ({_format_bytes(current)} > {_format_bytes(target_bytes)}). Reduzindo…"
                        )
                        ok2, msg2 = _shrink_gif_to_target(ffmpeg, gif, target_bytes, base_fps=fps, log_put=self._append_log)
                        if ok2:
                            self._append_log(f"OK: {gif.name} ficou com {_format_bytes(gif.stat().st_size)}")
                        else:
                            self._append_log(f"Aviso: {gif.name} -> {msg2}")

                progress += 1
                self._log_queue.put(("progress", progress))

            self._log_queue.put(("done", conv_ok, conv_failed, comp_ok, comp_failed, str(out_dir)))

        self._worker = threading.Thread(target=work, daemon=True)
        self._worker.start()


def main() -> None:
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
