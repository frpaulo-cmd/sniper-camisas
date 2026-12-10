import sqlite3
import time
import logging
import threading
import urllib.parse
import requests
from datetime import datetime
from playwright.sync_api import sync_playwright

# ==========================================
# CONFIGURAÇÕES INICIAIS
# ==========================================
TELEGRAM_TOKEN = "9071293700:AAFjDalDZmVqLT_COLE_O_RESTANTE_DO_TOKEN_AQUI"
TELEGRAM_CHAT_ID = "1825521391"

BUSCAS_INICIAIS = [
    "camisa flamengo 1988",
    "camisa gremio 1995",
    "camisa brasil topper",
]

PALAVRAS_BLOQUEADAS = [
    "replica", "réplica", "tailandesa", "infantil",
    "juvenil", "feminina", "baby look", "poster", "quadro"
]

PRECO_MAXIMO = 800.00
INTERVALO_SEGUNDOS = 240

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)

DB_PATH = "anuncios_vistos.db"
db_lock = threading.Lock()


def get_conn():
    return sqlite3.connect(DB_PATH, check_same_thread=False)


def inicializar_banco():
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS anuncios (
                id TEXT PRIMARY KEY,
                plataforma TEXT,
                titulo TEXT,
                preco REAL,
                data_captura TEXT
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS termos_busca (
                termo TEXT PRIMARY KEY,
                carga_feita INTEGER DEFAULT 0
            )
        """)
        cursor.execute("SELECT COUNT(*) FROM termos_busca")
        if cursor.fetchone()[0] == 0:
            for t in BUSCAS_INICIAIS:
                cursor.execute(
                    "INSERT OR IGNORE INTO termos_busca (termo, carga_feita) VALUES (?, 0)",
                    (t.lower().strip(),),
                )
        conn.commit()
        conn.close()


def obter_termos():
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT termo, carga_feita FROM termos_busca ORDER BY termo ASC")
        rows = cursor.fetchall()
        conn.close()
        return rows


def adicionar_termo_db(termo):
    termo_limpo = termo.lower().strip()
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO termos_busca (termo, carga_feita) VALUES (?, 0)",
            (termo_limpo,),
        )
        inserido = cursor.rowcount > 0
        conn.commit()
        conn.close()
        return inserido


def remover_termo_db(termo):
    termo_limpo = termo.lower().strip()
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM termos_busca WHERE termo = ?", (termo_limpo,))
        removido = cursor.rowcount > 0
        conn.commit()
        conn.close()
        return removido


def marcar_carga_feita(termo):
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("UPDATE termos_busca SET carga_feita = 1 WHERE termo = ?", (termo,))
        conn.commit()
        conn.close()


def ja_foi_visto(item_id):
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM anuncios WHERE id = ?", (item_id,))
        visto = cursor.fetchone() is not None
        conn.close()
        return visto


def marcar_como_visto(item_id, plataforma, titulo, preco):
    with db_lock:
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO anuncios (id, plataforma, titulo, preco, data_captura) VALUES (?, ?, ?, ?, ?)",
            (item_id, plataforma, titulo, preco, datetime.now().isoformat()),
        )
        conn.commit()
        conn.close()


def enviar_texto_telegram(texto):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(
            url,
            data={"chat_id": TELEGRAM_CHAT_ID, "text": texto, "parse_mode": "HTML"},
            timeout=15,
        )
    except requests.RequestException as e:
        logging.error(f"Erro ao enviar mensagem Telegram: {e}")


def enviar_alerta_telegram(plataforma, titulo, preco, link, foto_url, termo_busca, extra_info=""):
    preco_formatado = f"R$ {preco:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    emoji_plat = "🟡" if plataforma == "Mercado Livre" else "🟣"

    legenda = (
        f"{emoji_plat} <b>NOVO NO {plataforma.upper()}!</b>\n"
        f"🔎 <i>Busca: {termo_busca}</i>\n\n"
        f"👕 <b>{titulo}</b>\n"
        f"💰 <b>{preco_formatado}</b> {extra_info}\n\n"
        f"🔗 <a href='{link}'>ABRIR ANÚNCIO AGORA</a>"
    )

    url_api = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "photo": foto_url,
        "caption": legenda,
        "parse_mode": "HTML",
    }

    try:
        resp = requests.post(url_api, data=payload, timeout=15)
        if not resp.ok:
            enviar_texto_telegram(legenda)
        logging.info(f"[{plataforma}] Alerta enviado: {titulo} ({preco_formatado})")
    except requests.RequestException as e:
        logging.error(f"Erro ao enviar foto Telegram: {e}")


def escutar_comandos_telegram():
    offset = 0
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates"
    logging.info("Ouvinte de comandos do Telegram ativo!")

    while True:
        try:
            resp = requests.get(url, params={"offset": offset, "timeout": 30}, timeout=35)
            if not resp.ok:
                time.sleep(5)
                continue

            updates = resp.json().get("result", [])
            for update in updates:
                offset = update["update_id"] + 1
                msg = update.get("message", {})
                chat_id = str(msg.get("chat", {}).get("id", ""))
                texto = msg.get("text", "").strip()

                if chat_id != str(TELEGRAM_CHAT_ID) or not texto:
                    continue

                if texto.startswith("/adicionar "):
                    novo_termo = texto.replace("/adicionar ", "", 1).strip()
                    if novo_termo:
                        if adicionar_termo_db(novo_termo):
                            enviar_texto_telegram(
                                f"✅ Termo adicionado: <b>{novo_termo.lower()}</b>\n"
                                f"<i>Vou catalogar os anúncios existentes na próxima rodada e te aviso assim que surgir novidade!</i>"
                            )
                        else:
                            enviar_texto_telegram(f"⚠️ O termo <b>{novo_termo.lower()}</b> já está na sua lista.")

                elif texto.startswith("/remover "):
                    termo_rem = texto.replace("/remover ", "", 1).strip()
                    if remover_termo_db(termo_rem):
                        enviar_texto_telegram(f"🗑️ Termo removido: <b>{termo_rem.lower()}</b>")
                    else:
                        enviar_texto_telegram(f"❌ Não encontrei <b>{termo_rem.lower()}</b> na lista.")

                elif texto == "/lista":
                    termos = obter_termos()
                    if not termos:
                        enviar_texto_telegram("📭 Sua lista está vazia. Use <code>/adicionar camisa time ano</code>.")
                    else:
                        linhas = [f"• <code>{t[0]}</code> {'✅' if t[1] else '⏳ (catalogando)'}" for t in termos]
                        enviar_texto_telegram("📋 <b>Buscas monitoradas no momento:</b>\n\n" + "\n".join(linhas))

                elif texto == "/status":
                    with db_lock:
                        conn = get_conn()
                        c = conn.cursor()
                        c.execute("SELECT COUNT(*) FROM anuncios")
                        total_vistos = c.fetchone()[0]
                        conn.close()
                    enviar_texto_telegram(
                        f"🤖 <b>Sniper Online!</b>\n"
                        f"📦 Anúncios já catalogados no histórico: <b>{total_vistos}</b>\n\n"
                        f"<b>Comandos:</b>\n"
                        f"<code>/adicionar termo</code>\n"
                        f"<code>/remover termo</code>\n"
                        f"<code>/lista</code>"
                    )

        except Exception as e:
            logging.error(f"Erro no listener do Telegram: {e}")
            time.sleep(5)


def passa_nos_filtros(titulo, preco):
    titulo_lower = titulo.lower()
    for bloqueada in PALAVRAS_BLOQUEADAS:
        if bloqueada.lower() in titulo_lower:
            return False
    if PRECO_MAXIMO is not None and preco > PRECO_MAXIMO:
        return False
    return True


def buscar_mercado_livre(termo):
    url = "https://api.mercadolibre.com/sites/MLB/search"
    params = {"q": termo, "sort": "date_desc", "limit": 25}
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        itens = []
        for item in resp.json().get("results", []):
            condicao = "Usado" if item.get("condition") == "used" else "Novo"
            foto = item.get("thumbnail", "").replace("-I.jpg", "-O.jpg")
            itens.append({
                "id": f"ML_{item.get('id')}",
                "plataforma": "Mercado Livre",
                "titulo": item.get("title", ""),
                "preco": float(item.get("price", 0)),
                "link": item.get("permalink", ""),
                "foto": foto,
                "extra": f"({condicao})",
            })
        return itens
    except Exception as e:
        logging.error(f"Erro ML ('{termo}'): {e}")
        return []


def buscar_enjoei(browser_context, termo):
    termo_encoded = urllib.parse.quote(termo)
    url = f"https://www.enjoei.com.br/s?q={termo_encoded}&sort=newest"
    itens = []
    page = browser_context.new_page()

    def interceptar_resposta(response):
        if ("search" in response.url or "graphql" in response.url) and response.status == 200:
            try:
                data = response.json()
                produtos = []
                if isinstance(data, dict):
                    produtos = (
                        data.get("products")
                        or data.get("data", {}).get("search", {}).get("products", [])
                        or data.get("edges", [])
                    )
                for prod in produtos:
                    node = prod.get("node", prod) if isinstance(prod, dict) else {}
                    prod_id = node.get("id") or node.get("objectID")
                    titulo = node.get("title") or node.get("name")
                    slug = node.get("slug") or node.get("path", "")
                    preco_raw = node.get("price", {})
                    preco = float(preco_raw.get("current") or preco_raw.get("value") or 0) if isinstance(preco_raw, dict) else float(preco_raw or 0)

                    fotos = node.get("photos") or node.get("images") or []
                    foto_url = ""
                    if fotos and isinstance(fotos, list):
                        primeira = fotos[0]
                        if isinstance(primeira, dict):
                            foto_url = primeira.get("url") or f"https://photos.enjoei.com.br/public/1200x1200/{primeira.get('image_public_id')}.jpg"
                        elif isinstance(primeira, str):
                            foto_url = primeira

                    tamanho = node.get("size") or ""
                    extra = f"| Tam: {tamanho}" if tamanho else ""

                    if prod_id and titulo:
                        link = slug if slug.startswith("http") else f"https://www.enjoei.com.br/p/{slug.lstrip('/')}"
                        itens.append({
                            "id": f"ENJ_{prod_id}",
                            "plataforma": "Enjoei",
                            "titulo": titulo,
                            "preco": preco,
                            "link": link,
                            "foto": foto_url,
                            "extra": extra,
                        })
            except Exception:
                pass

    page.on("response", interceptar_resposta)

    try:
        page.route("**/*.{woff,woff2,ttf,css}", lambda route: route.abort())
        page.goto(url, wait_until="networkidle", timeout=25000)
        page.wait_for_timeout(2000)
    except Exception as e:
        logging.warning(f"Aviso Enjoei ('{termo}'): {e}")
    finally:
        page.close()

    return itens


def executar():
    inicializar_banco()

    t_telegram = threading.Thread(target=escutar_comandos_telegram, daemon=True)
    t_telegram.start()

    enviar_texto_telegram("🚀 <b>Sniper de Camisas iniciado!</b>\nEnvie <code>/lista</code> para ver suas buscas ou <code>/status</code> para ajuda.")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800},
            locale="pt-BR",
        )

        try:
            while True:
                termos_ativos = obter_termos()

                for termo, carga_feita in termos_ativos:
                    resultados_ml = buscar_mercado_livre(termo)
                    resultados_enj = buscar_enjoei(context, termo)
                    todos = resultados_ml + resultados_enj
                    novos = 0

                    for item in todos:
                        if ja_foi_visto(item["id"]):
                            continue

                        marcar_como_visto(item["id"], item["plataforma"], item["titulo"], item["preco"])

                        if carga_feita == 1 and passa_nos_filtros(item["titulo"], item["preco"]):
                            enviar_alerta_telegram(
                                plataforma=item["plataforma"],
                                titulo=item["titulo"],
                                preco=item["preco"],
                                link=item["link"],
                                foto_url=item["foto"],
                                termo_busca=termo,
                                extra_info=item["extra"],
                            )
                            novos += 1
                            time.sleep(1)

                    if carga_feita == 0:
                        marcar_carga_feita(termo)
                        logging.info(f"[Carga inicial] '{termo}': {len(todos)} anúncios catalogados.")
                    elif novos > 0:
                        logging.info(f"'{termo}': {novos} alerta(s) enviado(s).")

                    time.sleep(3)

                time.sleep(INTERVALO_SEGUNDOS)
        finally:
            browser.close()


if __name__ == "__main__":
    executar()
