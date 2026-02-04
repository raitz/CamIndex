"""
gravador_cameras_gui_grid.py (Revisão 9 - Pasta Padrão + MP4 Seekable)

Mudanças:
- Agora existe apenas UMA pasta de salvamento para todas as câmeras (pasta padrão).
- Essa pasta padrão é salva no arquivo `cameras.json`.
- O campo "Pasta" por câmera foi removido.
- Todas as gravações usam a mesma pasta configurada.
- Ao parar a gravação ou fechar o programa, os vídeos são processados com ffmpeg para gerar MP4 seekable.
"""

import tkinter as tk
from tkinter import filedialog, messagebox, font
import threading
import os
import datetime
import subprocess
import json
import requests
import re
import time
from PIL import Image, ImageTk, ImageDraw

try:
    import pystray
    PYSTRAY_AVAILABLE = True
except ImportError:
    PYSTRAY_AVAILABLE = False

try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
    PLAYWRIGHT_AVAILABLE = True
except Exception:
    PLAYWRIGHT_AVAILABLE = False

CONFIG_FILE = 'cameras.json'


def rounded_rect(canvas, x1, y1, x2, y2, radius=20, **kwargs):
    points = [x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
              x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
              x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1]
    return canvas.create_polygon(points, **kwargs, smooth=True)

class RoundButton(tk.Canvas):
    def __init__(self, master, text, command, bg, fg, hover_bg, radius=16, font_family='monospace'):
        super().__init__(master, width=radius*2, height=radius*2, bg=master.cget('bg'), highlightthickness=0)
        self.command = command
        self.bg, self.fg, self.hover_bg = bg, fg, hover_bg
        self.radius = radius
        self.circle = self.create_oval(2, 2, radius*2-2, radius*2-2, fill=bg, outline="")
        button_font = font.Font(family=font_family, size=11, weight="bold")
        self.text = self.create_text(radius, radius, text=text, fill=fg, font=button_font)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
    def _on_enter(self, event): self.itemconfig(self.circle, fill=self.hover_bg)
    def _on_leave(self, event): self.itemconfig(self.circle, fill=self.bg)
    def _on_click(self, event): 
        if self.command: self.command()

def buscar_stream_url_html(site_url):
    try:
        resp = requests.get(site_url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200: return None, f"Status {resp.status_code}"
        m3u8 = re.findall(r"(https?://[^\s'\"<>]+\.m3u8[^\s'\"<>]*)", resp.text)
        if m3u8: return m3u8[0], None
        mpd = re.findall(r"(https?://[^\s'\"<>]+\.mpd[^\s'\"<>]*)", resp.text)
        if mpd: return mpd[0], None
        return None, "Nenhum link .m3u8 ou .mpd encontrado."
    except Exception as e: return None, f"Erro HTML: {e}"

def buscar_stream_url_playwright(site_url, wait_seconds=8):
    if not PLAYWRIGHT_AVAILABLE: return None, "Playwright não instalado."
    try:
        with sync_playwright() as p:
            browser = p.firefox.launch(headless=True)
            page = browser.new_page()
            encontrados = []
            page.on("request", lambda req: encontrados.append(req.url) if ".m3u8" in req.url or ".mpd" in req.url else None)
            page.goto(site_url, timeout=30000)
            page.wait_for_timeout(wait_seconds * 1000)
            browser.close()
            if encontrados: return encontrados[0], None
            return None, "Nenhum link detectado (JS)."
    except PlaywrightTimeoutError: return None, "Timeout no Playwright."
    except Exception as e: return None, f"Erro Playwright: {e}"

class Camera:
    def __init__(self, nome, url):
        self.nome, self.url = nome, url
        self.gravando, self.process, self.thread = False, None, None
        self._timer_thread, self._start_time, self.elapsed_seconds = None, None, 0
        self.widget_refs = {}
        self.last_file_path = None

    def start(self, pasta_padrao):
        if self.gravando: return
        os.makedirs(pasta_padrao, exist_ok=True)
        self._start_time, self.elapsed_seconds, self.gravando = time.time(), 0, True
        self.thread = threading.Thread(target=self._gravar_loop, args=(pasta_padrao,), daemon=True); self.thread.start()
        self._timer_thread = threading.Thread(target=self._timer_loop, daemon=True); self._timer_thread.start()

    def stop(self):
        if not self.gravando: return
        self.gravando = False
        if self.process:
            try: self.process.terminate(); self.process.wait(timeout=8)
            except subprocess.TimeoutExpired: self.process.kill(); self.process.wait(timeout=5)
        self._start_time, self.elapsed_seconds = None, 0
        # Após parar, processa o vídeo para MP4 seekable
        if self.last_file_path and os.path.exists(self.last_file_path):
            self._processar_mp4_seekable(self.last_file_path)

    def _gravar_loop(self, pasta_padrao):
        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        nome_seguro = re.sub(r"[^\w\-_\. ]", "_", self.nome)
        filepath = os.path.join(pasta_padrao, f"{nome_seguro}_{ts}.mp4")
        self.last_file_path = filepath
        cmd = ["streamlink", self.url, "best", "-o", filepath]
        try:
            self.process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.process.wait()
        except Exception as e: print(f"[ERRO gravação] {e}")
        finally: self.process, self.gravando = None, False

    def _processar_mp4_seekable(self, file_path):
        tmp_path = file_path.replace(".mp4", "_seekable.mp4")
        cmd = ["ffmpeg", "-y", "-i", file_path, "-c", "copy", "-fflags", "+genpts", tmp_path]
        try:
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
            os.replace(tmp_path, file_path)
            print(f"[INFO] Vídeo processado para seekable: {file_path}")
        except Exception as e:
            print(f"[ERRO] Não foi possível processar {file_path}: {e}")

    def _timer_loop(self):
        while self.gravando:
            if self._start_time:
                self.elapsed_seconds = int(time.time() - self._start_time)
                if lbl := self.widget_refs.get('label_timer'): lbl.config(text=format_seconds(self.elapsed_seconds))
            time.sleep(1)
        if lbl := self.widget_refs.get('label_timer'): lbl.config(text="")

def format_seconds(s):
    h, m, ss = s // 3600, (s % 3600) // 60, s % 60
    return f"{h:02d}:{m:02d}:{ss:02d}" if h else f"{m:02d}:{ss:02d}"

class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Gravador de Câmeras")
        self.root.geometry("1280x800")

        self.primary_color, self.secondary_color = "#FC6057", "#FD825B"
        self.hover_color = "#E1564D"
        self.bg, self.card_bg = "#2E2E2E", "#333333"
        self.text_fg, self.input_bg, self.button_fg = "#FFFFFF", "#4A4A4A", "#FFFFFF"

        self.root.configure(bg=self.bg)
        self.cameras, self.camera_widgets = [], {}
        self.tray_icon = None
        self.pasta_padrao = os.path.join(os.path.expanduser("~"), "Videos_Cameras")

        self.base_font_family = "Consolas"
        try:
            root.winfo_toplevel().tk.call('font', 'actual', (self.base_font_family, 10))
        except tk.TclError:
            self.base_font_family = "Menlo"
            try:
                root.winfo_toplevel().tk.call('font', 'actual', (self.base_font_family, 10))
            except tk.TclError:
                self.base_font_family = "monospace"

        self.title_font = font.Font(family=self.base_font_family, size=12, weight="bold")
        self.status_font = font.Font(family=self.base_font_family, size=10)
        self.timer_font = font.Font(family=self.base_font_family, size=10, weight="bold")

        self._build_inputs()
        self._build_grid()
        self.carregar_cameras()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

    def on_closing(self):
        for cam in self.cameras:
            if cam.gravando: cam.stop()  # Garante que processa o MP4 seekable
        if not PYSTRAY_AVAILABLE: self.quit_app(); return
        response = messagebox.askyesnocancel("Fechar Aplicação", "Deseja mover para a bandeja do sistema?", icon='question')
        if response is True: self.hide_to_tray()
        elif response is False: self.quit_app()

    def hide_to_tray(self):
        self.root.withdraw()
        if not self.tray_icon: self.setup_tray_icon()

    def show_from_tray(self):
        if self.tray_icon: self.tray_icon.stop(); self.tray_icon = None
        self.root.after(0, self.root.deiconify)

    def quit_app(self):
        if self.tray_icon: self.tray_icon.stop()
        for cam in self.cameras:
            if cam.gravando: cam.stop()
        self.root.quit()

    def create_tray_image(self):
        image = Image.new('RGB', (64, 64), (0, 0, 0, 0))
        dc = ImageDraw.Draw(image)
        dc.ellipse((16, 16, 48, 48), fill=self.primary_color)
        return image

    def setup_tray_icon(self):
        if not PYSTRAY_AVAILABLE: return
        image = self.create_tray_image()
        menu = (pystray.MenuItem('Mostrar', self.show_from_tray, default=True), pystray.MenuItem('Sair', self.quit_app))
        self.tray_icon = pystray.Icon("Gravador", image, "Gravador de Câmeras", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def _build_inputs(self):
        f = tk.Frame(self.root, bg=self.bg); f.pack(padx=20, pady=20, fill="x")
        f.grid_columnconfigure(1, weight=1)
        
        common_entry = {'bg': self.input_bg, 'fg': self.text_fg, 'relief': "flat", 'insertbackground': self.text_fg, 'font': (self.base_font_family, 10)}
        label_font = (self.base_font_family, 10)

        tk.Label(f, text="Nome:", bg=self.bg, fg=self.text_fg, font=label_font).grid(row=0, column=0, sticky="w", pady=2, padx=5)
        self.entry_nome = tk.Entry(f, **common_entry); self.entry_nome.grid(row=0, column=1, padx=10, sticky="ew")
        tk.Label(f, text="URL:", bg=self.bg, fg=self.text_fg, font=label_font).grid(row=1, column=0, sticky="w", pady=2, padx=5)
        self.entry_url = tk.Entry(f, **common_entry); self.entry_url.grid(row=1, column=1, padx=10, sticky="ew")
        
        # Config pasta padrão
        tk.Label(f, text="Pasta Padrão:", bg=self.bg, fg=self.text_fg, font=label_font).grid(row=2, column=0, sticky="w", pady=2, padx=5)
        self.entry_pasta_padrao = tk.Entry(f, **common_entry)
        self.entry_pasta_padrao.grid(row=2, column=1, padx=10, sticky="ew")
        self.entry_pasta_padrao.insert(0, self.pasta_padrao)
        tk.Button(f, text="Selecionar", command=self.selecionar_pasta_padrao, bg=self.secondary_color, fg=self.button_fg, relief="flat", font=(self.base_font_family, 9)).grid(row=2, column=2, padx=5)

        b = tk.Frame(f, bg=self.bg); b.grid(row=3, column=1, pady=10, sticky="w", padx=10)
        btn_style = {'bg': self.primary_color, 'fg': self.button_fg, 'relief': 'flat', 'padx': 8, 'pady': 4, 'font': (self.base_font_family, 9)}
        tk.Button(b, text="Adicionar por Link", command=self.adicionar_por_link, **btn_style).pack(side="left", padx=(0, 6))
        tk.Button(b, text="Adicionar por m3u8", command=self.adicionar_por_m3u8, **btn_style).pack(side="left", padx=6)
        tk.Button(b, text="Adicionar por mpd", command=self.adicionar_por_mpd, **btn_style).pack(side="left", padx=6)

    def _build_grid(self):
        outer = tk.Frame(self.root, bg=self.bg); outer.pack(padx=10, pady=10, fill="both", expand=True)
        self.canvas = tk.Canvas(outer, bg=self.bg, highlightthickness=0)
        self.scrollbar = tk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.scrollable = tk.Frame(self.canvas, bg=self.bg)
        self.scrollable.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scrollable, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True); self.scrollbar.pack(side="right", fill="y")
        self.root.bind("<Configure>", self._reflow_cards)

    def selecionar_pasta_padrao(self):
        if p := filedialog.askdirectory(): 
            self.entry_pasta_padrao.delete(0, tk.END)
            self.entry_pasta_padrao.insert(0, p)
            self.pasta_padrao = p
            self.salvar_cameras()

    def adicionar_por_link(self):
        n, s = self.entry_nome.get().strip(), self.entry_url.get().strip()
        if not all((n, s)): return messagebox.showwarning("Campos Vazios", "Preencha nome e URL.")
        url, err = buscar_stream_url_html(s)
        if url: return self._add_camera(n, url)
        if PLAYWRIGHT_AVAILABLE:
            url2, err2 = buscar_stream_url_playwright(s)
            if url2: return self._add_camera(n, url2)
            messagebox.showerror("Erro na Busca", f"Playwright: {err2}")
        else: messagebox.showerror("Erro na Busca", f"HTML: {err}")

    def adicionar_por_m3u8(self):
        n, u = self.entry_nome.get().strip(), self.entry_url.get().strip()
        if not all((n, u)): return messagebox.showwarning("Campos Vazios", "Preencha nome e URL.")
        if ".m3u8" not in u: return messagebox.showwarning("URL Inválida", "A URL não parece ser um link .m3u8.")
        self._add_camera(n, u)

    def adicionar_por_mpd(self):
        n, u = self.entry_nome.get().strip(), self.entry_url.get().strip()
        if not all((n, u)): return messagebox.showwarning("Campos Vazios", "Preencha nome e URL.")
        if ".mpd" not in u: return messagebox.showwarning("URL Inválida", "A URL não parece ser um link .mpd.")
        self._add_camera(n, u)

    def _add_camera(self, nome, url):
        cam = Camera(nome, url); self.cameras.append(cam)
        card_w, card_h = 360, 320
        wrapper = tk.Frame(self.scrollable, bg=self.bg)
        card_canvas = tk.Canvas(wrapper, width=card_w, height=card_h, bg=self.bg, highlightthickness=0)
        card_canvas.pack()
        rounded_rect(card_canvas, 5, 5, card_w - 5, card_h - 5, radius=20, fill=self.card_bg, outline="#222222")
        ph = tk.Label(card_canvas, text="Carregando...", bg=self.input_bg, fg="#AAAAAA", font=(self.base_font_family, 10))
        card_canvas.create_window(card_w/2, 105, window=ph, width=320, height=180)
        lbl_title = tk.Label(card_canvas, text=nome, bg=self.card_bg, fg=self.text_fg, font=self.title_font)
        card_canvas.create_window(card_w/2, 215, window=lbl_title)
        status_frame = tk.Frame(card_canvas, bg=self.card_bg)
        ls = tk.Label(status_frame, text="Parada", bg=self.card_bg, fg=self.secondary_color, font=self.status_font)
        ls.pack(side="left")
        lt = tk.Label(status_frame, text="", bg=self.card_bg, fg=self.text_fg, font=self.timer_font)
        lt.pack(side="left", padx=10)
        card_canvas.create_window(card_w/2, 245, window=status_frame)
        buttons_frame = tk.Frame(card_canvas, bg=self.card_bg)
        RoundButton(buttons_frame, "▶", lambda c=cam: self.iniciar_camera(c), self.primary_color, self.button_fg, self.hover_color, font_family=self.base_font_family).pack(side="left", padx=10)
        RoundButton(buttons_frame, "■", lambda c=cam: self.parar_camera(c), self.primary_color, self.button_fg, self.hover_color, font_family=self.base_font_family).pack(side="left", padx=10)
        RoundButton(buttons_frame, "🗑", lambda c=cam: self.remover_camera(c), self.secondary_color, self.button_fg, self.hover_color, font_family=self.base_font_family).pack(side="left", padx=10)
        card_canvas.create_window(card_w/2, 285, window=buttons_frame)
        cam.widget_refs = {'preview_holder': ph, 'label_status': ls, 'label_timer': lt}
        self.camera_widgets[cam] = wrapper
        self._reflow_cards(); self._atualizar_status(cam)
        threading.Thread(target=self.atualizar_preview, args=(cam,), daemon=True).start()
        self.salvar_cameras()

    def _reflow_cards(self, event=None):
        if not self.camera_widgets: return
        w = self.canvas.winfo_width(); card_w = 360 + 20
        cols = max(1, w // card_w)
        for i, (cam, wrap) in enumerate(self.camera_widgets.items()):
            wrap.grid_forget(); row, col = i // cols, i % cols
            wrap.grid(row=row, column=col, padx=10, pady=10, sticky="nw")

    def iniciar_camera(self, cam): cam.start(self.pasta_padrao); self._atualizar_status(cam)
    def parar_camera(self, cam): cam.stop(); self._atualizar_status(cam)

    def remover_camera(self, cam):
        if cam.gravando: cam.stop()
        if cam in self.camera_widgets: self.camera_widgets[cam].destroy(); del self.camera_widgets[cam]
        if cam in self.cameras: self.cameras.remove(cam); self.salvar_cameras(); self._reflow_cards()

    def _atualizar_status(self, cam):
        if lbl := cam.widget_refs.get('label_status'):
            is_recording = cam.gravando
            lbl.config(text="Gravando" if is_recording else "Parada", fg=self.primary_color if is_recording else self.secondary_color)

    def atualizar_preview(self, cam):
        try:
            temp_folder = os.path.join(os.path.expanduser("~"), ".camera_recorder_previews")
            os.makedirs(temp_folder, exist_ok=True)
            path = os.path.join(temp_folder, f"{re.sub(r'[^A-Za-z0-9_.-]', '_', cam.nome)}_preview.jpg")
            cmd = ["ffmpeg", "-y", "-i", cam.url, "-frames:v", "1", "-q:v", "5", "-s", "320x180", path]
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
            if proc.returncode == 0 and os.path.exists(path):
                img = Image.open(path)
                tk_img = ImageTk.PhotoImage(img)
                if holder := cam.widget_refs.get('preview_holder'):
                    self.root.after(0, lambda: holder.config(image=tk_img, text="") or setattr(holder, "image", tk_img))
        except Exception as e: print(f"Erro ao atualizar preview para {cam.nome}: {e}")

    def salvar_cameras(self):
        data = {
            'pasta_padrao': self.entry_pasta_padrao.get().strip(),
            'cameras': [{'nome': c.nome, 'url': c.url} for c in self.cameras]
        }
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f: json.dump(data, f, indent=4, ensure_ascii=False)

    def carregar_cameras(self):
        if not os.path.exists(CONFIG_FILE): return
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f: data = json.load(f)
            if 'pasta_padrao' in data: 
                self.pasta_padrao = data['pasta_padrao']
                self.entry_pasta_padrao.delete(0, tk.END)
                self.entry_pasta_padrao.insert(0, self.pasta_padrao)
            for c in data.get('cameras', []): self._add_camera(c['nome'], c['url'])
        except (json.JSONDecodeError, KeyError):
            messagebox.showerror("Erro de Configuração", f"Não foi possível carregar '{CONFIG_FILE}'.")

if __name__ == "__main__":
    if not PYSTRAY_AVAILABLE:
        print("Aviso: 'pystray' não encontrado. A funcionalidade de bandeja estará desativada.")
        print("Instale com: pip install pystray")
    root = tk.Tk()
    app = App(root)
    root.mainloop()
