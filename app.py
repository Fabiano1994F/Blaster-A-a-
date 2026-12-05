import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from functools import wraps
import urllib.parse
from flask import Flask, jsonify, redirect, render_template, request, session, url_for

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "blaster-acai-chave-secreta-2026-sp")

# CREDENCIAIS DO PAINEL DE PEDIDOS
# Dica: Configure ADMIN_USUARIO e ADMIN_SENHA nas Environment Variables do Render
ADMIN_USUARIO = os.environ.get("ADMIN_USUARIO", "fabiano")
ADMIN_SENHA = os.environ.get("ADMIN_SENHA", "blaster2026")

# CONFIGURAÇÕES DA LOJA
NOME_LOJA = "BLASTER AÇAÍ & GELADINHO"
TELEFONE_LOJA = "5511985679953"
ENDERECO_LOJA = "R. Praia da Luz, 58 - Jardim Alto Alegre (Zona Leste), São Paulo - SP, 03917-140"
LIMITE_GRATIS = 3
PRECO_ADICIONAL = 2.50
DB_NAME = "pedidos.db"
FUSO_SP = timezone(timedelta(hours=-3))

# CONFIGURAÇÕES PIX (PAGBANK)
CHAVE_PIX = "+5511981530914"
NOME_RECEBEDOR = "BLASTER ACAI E GELADINHO"  # Sem acentos (máx. 25 caracteres)
CIDADE_RECEBEDOR = "SAO PAULO"              # Sem acentos (máx. 15 caracteres)

# CARDÁPIO DE AÇAÍ
TAMANHOS = [
    {"id": "300ml", "nome": "Copo 300ml", "preco": 14.00},
    {"id": "400ml", "nome": "Copo 400ml", "preco": 16.00},
    {"id": "700ml", "nome": "Copo 700ml", "preco": 22.00},
]

# COMPLEMENTOS DO AÇAÍ (Com imagem)
COMPLEMENTOS = [
    {"nome": "Sucrilhos", "img": "sucrilhos.jpeg"},
    {"nome": "Leite Condensado", "img": "leitecondensado.jpeg"},
    {"nome": "Leite em Pó", "img": "leiteempo.jpeg"},
    {"nome": "Granola", "img": "granola.jpeg"},
    {"nome": "Nescau Cereal", "img": "nescaucereal.jpeg"},
    {"nome": "Paçoca Triturada", "img": "pacoca.jpeg"},
    {"nome": "Amendoim Triturado", "img": "amendoimtriturado.jpeg"},
    {"nome": "Confeitos de Chocolate", "img": "confeitos.jpeg"},
]

ADICIONAIS_PAGOS = [
    {"id": "nutella", "nome": "Nutella", "preco": 4.00, "img": "nutella.jpeg"},
]

# CARDÁPIO DE GELADINHOS (Com imagem)
GELADINHOS_TRADICIONAIS = [
    {"id": "trad-abacate", "nome": "Abacate", "preco": 3.00, "img": "abacate.jpeg"},
    {"id": "trad-coco", "nome": "Coco", "preco": 3.00, "img": "coco.jpeg"},
    {"id": "trad-chocolate", "nome": "Chocolate", "preco": 3.00, "img": "chocolate.jpeg"},
    {"id": "trad-goiaba", "nome": "Goiaba", "preco": 3.00, "img": "goiaba.jpeg"},
    {"id": "trad-mousse-limao", "nome": "Mousse de Limão", "preco": 3.00, "img": "limao.jpeg"},
    {"id": "trad-laranja", "nome": "Laranja", "preco": 3.00, "img": "laranja.jpeg"},
    {"id": "trad-morango", "nome": "Morango", "preco": 3.00, "img": "morango.jpeg"},
    {"id": "trad-maracuja", "nome": "Maracujá", "preco": 3.00, "img": "maracuja.jpeg"},
    {"id": "trad-manga", "nome": "Manga", "preco": 3.00, "img": "manga.jpeg"},
    {"id": "trad-uva", "nome": "Uva", "preco": 3.00, "img": "uva.jpeg"},
]

GELADINHOS_GOURMET = [
    {"id": "gourmet-ninho-nutella", "nome": "Leite Ninho com Nutella", "preco": 5.00, "img": "ninhogourmet.jpeg"},
    {"id": "gourmet-limao-nutella", "nome": "Mousse de Limão com Nutella", "preco": 5.00, "img": "limaogourmet.jpeg"},
    {"id": "gourmet-morango-nutella", "nome": "Morango com Nutella", "preco": 5.00, "img": "morangogourmet.jpeg"},
    {"id": "gourmet-maracuja-nutella", "nome": "Maracujá com Nutella", "preco": 5.00, "img": "maracujagourmet.jpeg"},
]


# --- DECORADOR DE AUTENTICAÇÃO ---
def login_obrigatorio(f):
    @wraps(f)
    def funcao_protegida(*args, **kwargs):
        if not session.get("admin_logado"):
            if request.path.startswith("/api/"):
                return jsonify({"erro": "Não autorizado"}), 401
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return funcao_protegida


# --- GERADOR OFICIAL DE PIX COPIA E COLA (PADRÃO BANCO CENTRAL / EMV) ---
def _formatar_campo_emv(id_campo, valor):
    tamanho = f"{len(valor):02d}"
    return f"{id_campo}{tamanho}{valor}"


def _calcular_crc16(payload):
    crc = 0xFFFF
    polinomio = 0x1021
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            if (crc & 0x8000) != 0:
                crc = (crc << 1) ^ polinomio
            else:
                crc <<= 1
            crc &= 0xFFFF
    return f"{crc:04X}"


def gerar_pix_copia_e_cola(chave, nome, cidade, valor, txid="PEDIDO01"):
    nome_limpo = nome[:25].upper()
    cidade_limpa = cidade[:15].upper()
    valor_str = f"{valor:.2f}"
    txid_limpo = "".join(c for c in txid if c.isalnum())[:25] or "***"

    gui = _formatar_campo_emv("00", "br.gov.bcb.pix")
    chave_campo = _formatar_campo_emv("01", chave.strip())
    merchant_info = _formatar_campo_emv("26", gui + chave_campo)

    campo_txid = _formatar_campo_emv("05", txid_limpo)
    additional_data = _formatar_campo_emv("62", campo_txid)

    payload_sem_crc = (
        _formatar_campo_emv("00", "01")
        + merchant_info
        + _formatar_campo_emv("52", "0000")
        + _formatar_campo_emv("53", "986")
        + _formatar_campo_emv("54", valor_str)
        + _formatar_campo_emv("58", "BR")
        + _formatar_campo_emv("59", nome_limpo)
        + _formatar_campo_emv("60", cidade_limpa)
        + additional_data
        + "6304"
    )

    crc16 = _calcular_crc16(payload_sem_crc)
    return payload_sem_crc + crc16


# --- BANCO DE DADOS ---
def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db_connection()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pedidos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data_hora TEXT NOT NULL,
            cliente TEXT NOT NULL,
            endereco TEXT NOT NULL,
            pagamento TEXT NOT NULL,
            observacao TEXT,
            itens_json TEXT NOT NULL,
            total REAL NOT NULL,
            status TEXT DEFAULT 'Pendente'
        )
    """)
    conn.commit()
    conn.close()


def limpar_pedidos_antigos():
    hoje_str = datetime.now(FUSO_SP).strftime("%d/%m/%Y")
    conn = get_db_connection()
    conn.execute("DELETE FROM pedidos WHERE data_hora NOT LIKE ?", (f"{hoje_str}%",))
    conn.commit()
    conn.close()


init_db()


# --- ROTAS DE LOGIN E LOGOUT ---
@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("admin_logado"):
        return redirect(url_for("listar_pedidos"))

    erro = None
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip()
        senha = request.form.get("senha", "").strip()

        if usuario == ADMIN_USUARIO and senha == ADMIN_SENHA:
            session["admin_logado"] = True
            return redirect(url_for("listar_pedidos"))
        else:
            erro = "Usuário ou senha incorretos."

    return render_template("login.html", nome_loja=NOME_LOJA, erro=erro)


@app.route("/logout", methods=["GET"])
def logout():
    session.pop("admin_logado", None)
    return redirect(url_for("login"))


# --- ROTAS DAS PÁGINAS ---
@app.route("/", methods=["GET"])
def index():
    return render_template(
        "index.html",
        nome_loja=NOME_LOJA,
        tamanhos=TAMANHOS,
        complementos=COMPLEMENTOS,
        adicionais_pagos=ADICIONAIS_PAGOS,
        limite_gratis=LIMITE_GRATIS,
        preco_adicional=PRECO_ADICIONAL,
    )


@app.route("/geladinhos", methods=["GET"])
def geladinhos():
    return render_template(
        "geladinhos.html",
        nome_loja=NOME_LOJA,
        tradicionais=GELADINHOS_TRADICIONAIS,
        gourmet=GELADINHOS_GOURMET,
    )


@app.route("/carrinho", methods=["GET"])
def carrinho_pagina():
    return render_template(
        "carrinho.html",
        nome_loja=NOME_LOJA,
        endereco_loja=ENDERECO_LOJA,
    )


@app.route("/finalizar", methods=["POST"])
def finalizar():
    dados = request.get_json()
    nome = dados.get("nome", "").strip()
    modalidade_entrega = dados.get("modalidade_entrega", "Uber Flash")
    pagamento = dados.get("pagamento", "Pix")
    observacao = dados.get("observacao", "").strip()
    carrinho = dados.get("carrinho", [])

    if not carrinho:
        return jsonify({"erro": "O carrinho está vazio."}), 400

    # Validação de segurança: Uber Flash aceita apenas pagamento antecipado
    if modalidade_entrega == "Uber Flash":
        if pagamento not in ["Pix", "Cartão Online"]:
            pagamento = "Pix"
        texto_entrega = "Uber Flash Moto (Solicitado pelo cliente)"
    else:
        texto_entrega = "Retirada no Local"

    catalogo_geladinhos = {
        g["id"]: g for g in (GELADINHOS_TRADICIONAIS + GELADINHOS_GOURMET)
    }
    catalogo_pagos = {a["id"]: a for a in ADICIONAIS_PAGOS}

    total_geral = 0.0
    blocos_itens = []
    itens_validados = []
    contador_copos = 0

    for item in carrinho:
        tipo_item = item.get("tipo", "acai")

        if tipo_item == "geladinho":
            g_id = item.get("id")
            qtd = max(1, int(item.get("quantidade", 1)))
            g_obj = catalogo_geladinhos.get(g_id)
            if not g_obj:
                continue

            subtotal = g_obj["preco"] * qtd
            total_geral += subtotal
            categoria = "Gourmet" if g_id.startswith("gourmet") else "Tradicional"

            itens_validados.append({
                "numero": len(itens_validados) + 1,
                "tamanho": f"{qtd}x Geladinho {categoria} - {g_obj['nome']}",
                "complementos": [],
                "qtd_extras": 0,
                "subtotal": subtotal,
            })

            subtotal_fmt = f"{subtotal:.2f}".replace(".", ",")
            blocos_itens.append(
                f"🧊 *{qtd}x Geladinho {g_obj['nome']}* ({categoria}) — R$ {subtotal_fmt}"
            )
        else:
            contador_copos += 1
            tamanho_id = item.get("tamanho_id")
            escolhidos = item.get("complementos", [])
            pagos_ids = item.get("adicionais_pagos", [])

            tamanho_obj = next(
                (t for t in TAMANHOS if t["id"] == tamanho_id), TAMANHOS[0]
            )
            preco_base = tamanho_obj["preco"]

            qtd_escolhidos = len(escolhidos)
            qtd_extras = max(0, qtd_escolhidos - LIMITE_GRATIS)
            valor_extras = qtd_extras * PRECO_ADICIONAL

            valor_pagos = 0.0
            nomes_pagos_lista = []
            for p_id in pagos_ids:
                p_obj = catalogo_pagos.get(p_id)
                if p_obj:
                    valor_pagos += p_obj["preco"]
                    p_fmt = f"{p_obj['preco']:.2f}".replace(".", ",")
                    nomes_pagos_lista.append(f"{p_obj['nome']} (+ R$ {p_fmt})")

            subtotal_copo = preco_base + valor_extras + valor_pagos
            total_geral += subtotal_copo

            todos_complementos_painel = list(escolhidos) + nomes_pagos_lista

            itens_validados.append({
                "numero": len(itens_validados) + 1,
                "tamanho": f"Copo #{contador_copos}: {tamanho_obj['nome']}",
                "complementos": todos_complementos_painel,
                "qtd_extras": qtd_extras,
                "subtotal": subtotal_copo,
            })

            subtotal_fmt = f"{subtotal_copo:.2f}".replace(".", ",")
            linhas_comp = [f"   • {c}" for c in escolhidos]
            for np in nomes_pagos_lista:
                linhas_comp.append(f"   • *{np}*")

            lista_comp = (
                "\n".join(linhas_comp)
                if linhas_comp
                else "   • Sem complementos"
            )
            detalhe_extra = f" (+{qtd_extras} extra)" if qtd_extras > 0 else ""

            blocos_itens.append(
                f"🍨 *Copo #{contador_copos}: {tamanho_obj['nome']}* — R$ {subtotal_fmt}{detalhe_extra}\n"
                f"{lista_comp}"
            )

    # Salva no banco de dados SQLite usando o horário oficial de São Paulo
    data_hora_atual = datetime.now(FUSO_SP).strftime("%d/%m/%Y %H:%M")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO pedidos (data_hora, cliente, endereco, pagamento, observacao, itens_json, total)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data_hora_atual,
            nome,
            texto_entrega,
            pagamento,
            observacao,
            json.dumps(itens_validados, ensure_ascii=False),
            total_geral,
        ),
    )
    pedido_id = cursor.lastrowid
    conn.commit()
    conn.close()

    codigo_pix = ""
    if pagamento == "Pix":
        codigo_pix = gerar_pix_copia_e_cola(
            chave=CHAVE_PIX,
            nome=NOME_RECEBEDOR,
            cidade=CIDADE_RECEBEDOR,
            valor=total_geral,
            txid=f"PEDIDO{pedido_id:03d}",
        )

    total_geral_fmt = f"{total_geral:.2f}".replace(".", ",")
    texto_itens = "\n\n".join(blocos_itens)
    texto_obs = f"\n*Obs.:* {observacao}" if observacao else ""
    aviso_pgto_whats = (
        f"\n_(Aguardando link PagBank no valor de R$ {total_geral_fmt})_"
        if pagamento == "Cartão Online"
        else ""
    )

    mensagem = (
        f"*NOVO PEDIDO #{pedido_id:03d} - {NOME_LOJA}*\n\n"
        f"*Cliente:* {nome}\n\n"
        f"{texto_itens}\n\n"
        f"------------------------------\n"
        f"*TOTAL A PAGAR:* *R$ {total_geral_fmt}*\n\n"
        f"*Entrega:* {texto_entrega}\n"
        f"*Coleta/Retirada:* {ENDERECO_LOJA}\n"
        f"*Pagamento:* {pagamento}"
        f"{aviso_pgto_whats}"
        f"{texto_obs}"
    )

    texto_codificado = urllib.parse.quote(mensagem)
    url_whatsapp = f"https://wa.me/{TELEFONE_LOJA}?text={texto_codificado}"

    return jsonify({
        "url_whatsapp": url_whatsapp,
        "pedido_id": pedido_id,
        "pagamento": pagamento,
        "codigo_pix": codigo_pix,
        "total_formatado": f"R$ {total_geral_fmt}",
    })


@app.route("/pedidos", methods=["GET"])
@login_obrigatorio
def listar_pedidos():
    limpar_pedidos_antigos()
    conn = get_db_connection()
    rows = conn.execute("SELECT * FROM pedidos ORDER BY id DESC").fetchall()
    conn.close()

    pedidos = []
    for row in rows:
        pedidos.append({
            "id": row["id"],
            "data_hora": row["data_hora"],
            "cliente": row["cliente"],
            "endereco": row["endereco"],
            "pagamento": row["pagamento"],
            "observacao": row["observacao"],
            "itens": json.loads(row["itens_json"]),
            "total": row["total"],
            "status": row["status"],
        })

    return render_template("pedidos.html", pedidos=pedidos, nome_loja=NOME_LOJA)


@app.route("/api/ultimo-pedido", methods=["GET"])
@login_obrigatorio
def api_ultimo_pedido():
    limpar_pedidos_antigos()
    conn = get_db_connection()
    row = conn.execute("SELECT MAX(id) as max_id FROM pedidos").fetchone()
    conn.close()
    ultimo_id = row["max_id"] if row["max_id"] is not None else 0
    return jsonify({"ultimo_id": ultimo_id})


@app.route("/pedidos/<int:pedido_id>/concluir", methods=["POST"])
@login_obrigatorio
def concluir_pedido(pedido_id):
    conn = get_db_connection()
    conn.execute(
        "UPDATE pedidos SET status = 'Concluído' WHERE id = ?", (pedido_id,)
    )
    conn.commit()
    conn.close()
    return redirect(url_for("listar_pedidos"))


if __name__ == "__main__":
    app.run(debug=True)