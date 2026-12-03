from flask import Flask, render_template, request, redirect, url_for, flash, send_file, make_response
from extensions import db
from models import Registro, Pagamento, Produto, Consumo, Colheita
from datetime import datetime, timedelta
import os
import calendar
import io
import requests
from collections import defaultdict
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import cm
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
from sqlalchemy import extract

# Carregar variáveis de ambiente
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'chave_secreta_para_sessao')

# Configuração do Banco de Dados
# Tenta construir a URL a partir das variáveis individuais (estilo preferido do utilizador)
db_name = os.getenv('DB_NAME')
db_user = os.getenv('DB_USER')
db_password = os.getenv('DB_PASSWORD')
db_host = os.getenv('DB_HOST', 'localhost')
db_port = os.getenv('DB_PORT', '5432')

if db_name and db_user and db_password:
    database_url = f"postgresql://{db_user}:{db_password}@{db_host}:{db_port}/{db_name}"
else:
    # Se não houver variáveis individuais, tenta DATABASE_URL ou fallback para SQLite
    database_url = os.getenv('DATABASE_URL')
    if not database_url:
        database_url = 'sqlite:///' + os.path.join(os.path.abspath(os.path.dirname(__file__)), 'registros.db')

app.config['SQLALCHEMY_DATABASE_URI'] = database_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# Inicializar extensões
db.init_app(app)

# Formatos portugueses para as páginas
MESES_CURTOS = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez']

def _numero_pt(valor, casas):
    texto = f"{valor:,.{casas}f}"
    return texto.replace(',', ' ').replace('.', ',').replace(' ', ' ')

@app.template_filter('eur')
def filtro_eur(valor):
    """1234.5 -> '1 234,50 €'"""
    return _numero_pt(float(valor or 0), 2) + ' €'

@app.template_filter('qtd')
def filtro_qtd(valor):
    """Quantidades de stock: até 2 casas decimais, sem zeros a mais (2.4499999 -> '2,45')."""
    texto = _numero_pt(round(float(valor or 0), 2), 2)
    if ',' in texto:
        texto = texto.rstrip('0').rstrip(',')
    return texto

@app.template_filter('hm')
def filtro_hm(horas_decimais):
    """3.5 -> '3h 30m'"""
    total_min = int(round(float(horas_decimais or 0) * 60))
    h, m = divmod(total_min, 60)
    return f"{h}h {m:02d}m" if m else f"{h}h"

@app.template_filter('dia_curto')
def filtro_dia_curto(data):
    """date -> '9 nov'"""
    return f"{data.day} {MESES_CURTOS[data.month - 1]}"

@app.template_filter('iniciais')
def filtro_iniciais(nome):
    partes = (nome or '?').split()
    return (partes[0][0] + (partes[-1][0] if len(partes) > 1 else '')).upper()

def ler_preco(texto):
    """'12,50' ou '12.50' -> 12.5; vazio -> None"""
    texto = (texto or '').strip().replace('€', '').replace(' ', '').replace(',', '.')
    if not texto:
        return None
    try:
        valor = float(texto)
    except ValueError:
        return None
    return valor if valor > 0 else None

def taxa_horaria_para(ano):
    return 5.0 if ano >= 2026 else 4.5

# Configuração de Notificações
# O tópico do ntfy.sh fica só no .env: quem souber o nome consegue ler os alertas
NTFY_TOPIC = os.getenv('NTFY_TOPIC')

def enviar_notificacao_stock(produto):
    """Envia notificação via ntfy.sh quando o stock está baixo"""
    if not NTFY_TOPIC:
        return
    try:
        mensagem = f"⚠️ Alerta de Stock Baixo: {produto.nome}\nQuantidade atual: {produto.quantidade_atual} {produto.unidade}\nMínimo: {produto.quantidade_minima} {produto.unidade}"
        requests.post(
            f"https://ntfy.sh/{NTFY_TOPIC}",
            timeout=5,
            data=mensagem.encode('utf-8'),
            headers={
                "Title": "Alerta Quinta da Cerca",
                "Priority": "high",
                "Tags": "warning,package"
            }
        )
    except Exception as e:
        print(f"Erro ao enviar notificação: {e}")

# Função auxiliar para obter a semana atual
def obter_semana_atual():
    hoje = datetime.now().date()
    inicio_semana = hoje - timedelta(days=hoje.weekday())
    fim_semana = inicio_semana + timedelta(days=6)
    return inicio_semana, fim_semana

# Função para obter dados da semana
def obter_dados_semana(inicio_semana, fim_semana):
    # Buscar registros da semana
    registros_semana = Registro.query.filter(
        Registro.data >= inicio_semana,
        Registro.data <= fim_semana
    ).order_by(Registro.nome, Registro.data).all()
    
    # Organizar dados por pessoa e por dia da semana
    dados_semana = defaultdict(lambda: defaultdict(float))
    totais_semana = defaultdict(float)
    
    # Dias da semana em português
    dias_semana = ['Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta', 'Sábado', 'Domingo']
    
    # Inicializar dados para cada pessoa e dia
    for registro in registros_semana:
        nome = registro.nome
        dia_semana = dias_semana[registro.data.weekday()]
        valor = registro.valor_ganho()
        
        dados_semana[nome][dia_semana] += valor
        totais_semana[nome] += valor
    
    return dados_semana, totais_semana, dias_semana

@app.route('/totais-horas')
def totais_horas():
    # Buscar todos os registros ordenados por nome e data
    registros = Registro.query.order_by(Registro.nome, Registro.data).all()
    
    # Estrutura para armazenar os dados: dados[nome][ano] = {'horas': 0.0, 'valor': 0.0}
    dados = defaultdict(lambda: {
        'anos': defaultdict(lambda: {'horas': 0.0, 'valor': 0.0}),
        'total_horas': 0.0,
        'total_valor': 0.0
    })
    
    # Processar registros
    for registro in registros:
        ano = registro.data.year
        horas_decimais = registro.tempo_total_horas()
        valor_ganho = registro.valor_ganho()
        
        dados[registro.nome]['anos'][ano]['horas'] += horas_decimais
        dados[registro.nome]['anos'][ano]['valor'] += valor_ganho
        dados[registro.nome]['total_horas'] += horas_decimais
        dados[registro.nome]['total_valor'] += valor_ganho
    
    # Converter para lista ordenada para o template
    resultado = []
    for nome in sorted(dados.keys()):
        anos_info = []
        # Pegar anos ordenados
        anos_dict = dados[nome]['anos']
        anos_sorted = sorted(anos_dict.keys(), reverse=True)
        
        for ano in anos_sorted:
            total_horas_dec = anos_dict[ano]['horas']
            total_valor = anos_dict[ano]['valor']
            
            h = int(total_horas_dec)
            m = int((total_horas_dec - h) * 60)
            anos_info.append({
                'ano': ano,
                'horas_formatadas': f"{h}h {m:02d}m",
                'horas_decimais': total_horas_dec,
                'valor_num': total_valor,
                'valor_ganho': f"{total_valor:.2f}€"
            })
            
        # Total geral
        total_h_dec = dados[nome]['total_horas']
        total_v = dados[nome]['total_valor']
        h_geral = int(total_h_dec)
        m_geral = int((total_h_dec - h_geral) * 60)
        
        resultado.append({
            'nome': nome,
            'anos': anos_info,
            'horas_total': total_h_dec,
            'total_geral_horas': f"{h_geral}h {m_geral:02d}m",
            'total_geral_valor': f"{total_v:.2f}€"
        })
        
    return render_template('totais_horas.html', resultado=resultado)


# Rotas de Gestão de Stock

@app.route('/stocks')
def stocks():
    produtos = Produto.query.order_by(Produto.nome).all()
    # Identificar produtos com stock baixo
    alertas = []
    for p in produtos:
        if p.quantidade_atual <= p.quantidade_minima:
            alertas.append(p)
            
    com_preco = [p for p in produtos if p.tem_preco]
    valor_total = sum(p.valor_stock for p in com_preco)
    return render_template('stocks.html', produtos=produtos, alertas=alertas,
                           valor_total=valor_total,
                           sem_preco=len(produtos) - len(com_preco))

@app.route('/stocks/adicionar', methods=['POST'])
def adicionar_produto():
    nome = request.form.get('nome')
    unidade = request.form.get('unidade')
    quantidade_minima = float(request.form.get('quantidade_minima', 0))
    
    # Campos de embalagem
    tipo_embalagem = request.form.get('tipo_embalagem')
    capacidade_embalagem = float(request.form.get('capacidade_embalagem', 1))
    
    # Stock inicial em embalagens
    num_embalagens = float(request.form.get('num_embalagens_inicial', 0))
    quantidade_atual = num_embalagens * capacidade_embalagem
    
    # Verificar duplicados
    existente = Produto.query.filter_by(nome=nome).first()
    if existente:
        flash(f'Erro: Já existe um produto com o nome "{nome}".', 'danger')
        return redirect(url_for('stocks'))
    
    novo_produto = Produto(
        nome=nome,
        unidade=unidade,
        quantidade_atual=quantidade_atual,
        quantidade_minima=quantidade_minima,
        tipo_embalagem=tipo_embalagem,
        capacidade_embalagem=capacidade_embalagem,
        preco_embalagem=ler_preco(request.form.get('preco_embalagem'))
    )
    
    db.session.add(novo_produto)
    db.session.commit()
    
    flash('Produto adicionado com sucesso!', 'success')
    return redirect(url_for('stocks'))

@app.route('/stocks/movimento', methods=['POST'])
def movimento_stock():
    produto_id = request.form.get('produto_id')
    tipo = request.form.get('tipo') # 'entrada' ou 'saida'
    observacao = request.form.get('observacao')
    data_str = request.form.get('data')
    
    # Dados de quantidade
    modo_entrada = request.form.get('modo_entrada') # 'unidade' (kg/L) ou 'embalagem' (sacos/potes)
    qtd_input = float(request.form.get('quantidade'))
    
    data = datetime.strptime(data_str, '%Y-%m-%d').date() if data_str else datetime.now().date()
    
    produto = Produto.query.get_or_404(produto_id)
    
    # Calcular quantidade real em unidade base (kg/L)
    quantidade_real = qtd_input
    if modo_entrada == 'embalagem':
        quantidade_real = qtd_input * produto.capacidade_embalagem
    
    # Atualizar stock atual
    if tipo == 'entrada':
        produto.quantidade_atual += quantidade_real
    elif tipo == 'saida':
        if produto.quantidade_atual < quantidade_real:
            flash(f'Erro: Stock insuficiente de {produto.nome}!', 'danger')
            return redirect(url_for('stocks'))
        produto.quantidade_atual -= quantidade_real
        
        # Verificar se atingiu o nível mínimo e enviar notificação
        if produto.quantidade_atual <= produto.quantidade_minima:
            enviar_notificacao_stock(produto)
            flash(f'Atenção: O stock de {produto.nome} atingiu o nível mínimo!', 'warning')
        
    # Registar movimento
    movimento = Consumo(
        produto_id=produto.id,
        quantidade=quantidade_real,
        tipo=tipo,
        data=data,
        observacao=observacao
    )
    
    db.session.add(movimento)
    db.session.commit()
    
    flash('Movimento registado com sucesso!', 'success')
    return redirect(url_for('stocks'))

@app.route('/stocks/editar/<int:id>', methods=['POST'])
def editar_produto(id):
    produto = Produto.query.get_or_404(id)
    
    nome = request.form.get('nome')
    # Verificar duplicados se nome mudou
    if nome != produto.nome:
        existente = Produto.query.filter_by(nome=nome).first()
        if existente:
            flash(f'Erro: Já existe um produto com o nome "{nome}".', 'danger')
            return redirect(url_for('stocks'))
            
    produto.nome = nome
    produto.unidade = request.form.get('unidade')
    produto.quantidade_minima = float(request.form.get('quantidade_minima'))
    produto.tipo_embalagem = request.form.get('tipo_embalagem')
    produto.capacidade_embalagem = float(request.form.get('capacidade_embalagem'))
    produto.preco_embalagem = ler_preco(request.form.get('preco_embalagem'))
    
    db.session.commit()
    flash('Produto atualizado com sucesso!', 'success')
    return redirect(url_for('stocks'))

@app.route('/stocks/eliminar/<int:id>')
def eliminar_produto(id):
    produto = Produto.query.get_or_404(id)
    # Eliminar consumos associados antes de eliminar o produto
    for consumo in produto.consumos:
        db.session.delete(consumo)
        
    db.session.delete(produto)
    db.session.commit()
    flash('Produto e respetivo histórico eliminados com sucesso!', 'success')
    return redirect(url_for('stocks'))

@app.route('/stocks/limpar-tudo')
def limpar_stocks():
    try:
        # Apagar todos os consumos e produtos
        Consumo.query.delete()
        Produto.query.delete()
        db.session.commit()
        flash('Todos os produtos e movimentos foram apagados.', 'success')
    except Exception as e:
        db.session.rollback()
        flash(f'Erro ao limpar dados: {str(e)}', 'danger')
    return redirect(url_for('stocks'))

@app.route('/stocks/pdf')
def exportar_stocks_pdf():
    """PDF com o inventário atual (o que está em stock)."""
    produtos = Produto.query.order_by(Produto.nome).all()
    agora = datetime.now()

    def qtd_pdf(valor):
        return filtro_qtd(valor).replace(' ', ' ')

    verde = colors.HexColor('#2E6A3C')
    framboesa = colors.HexColor('#B8264A')
    tinta = colors.HexColor('#1D2A1F')
    cinza = colors.HexColor('#6F776C')
    linha = colors.HexColor('#E7E2D6')

    styles = getSampleStyleSheet()
    titulo = ParagraphStyle('T', parent=styles['Heading1'], fontSize=18, textColor=verde, spaceAfter=2)
    sub = ParagraphStyle('S', parent=styles['Normal'], fontSize=9.5, textColor=cinza)
    celula = ParagraphStyle('C', parent=styles['Normal'], fontSize=9.5, leading=12, textColor=tinta)
    celula_sub = ParagraphStyle('CS', parent=celula, fontSize=8, leading=10, textColor=cinza)

    baixos = [p for p in produtos if p.quantidade_atual <= p.quantidade_minima]
    com_preco = [p for p in produtos if p.tem_preco]
    valor_total = sum(p.valor_stock for p in com_preco)
    sem_preco = len(produtos) - len(com_preco)
    destaque = ParagraphStyle('D', parent=styles['Normal'], fontSize=13, leading=16, textColor=tinta, spaceBefore=6)

    elements = [
        Paragraph("Quinta da Cerca · Inventário de stock", titulo),
        Paragraph(
            f"{agora.strftime('%d/%m/%Y às %H:%M')} · {len(produtos)} produtos · "
            + (f"<font color='#B8264A'><b>{len(baixos)} com stock baixo</b></font>" if baixos else "tudo acima do mínimo"),
            sub
        ),
        Paragraph(
            f"Valor em stock: <b><font color='#2E6A3C'>{_eur_pdf(valor_total)}</font></b>"
            + (f" <font size='9' color='#A86A12'>({sem_preco} produto{'s' if sem_preco != 1 else ''} sem preço não contam)</font>" if sem_preco else ""),
            destaque
        ),
        Spacer(1, 0.5 * cm),
    ]

    if produtos:
        dados = [["Produto", "Em stock", "Embalagens", "Mínimo", "Valor", "Estado"]]
        for p in produtos:
            nome = [Paragraph(f"<b>{p.nome}</b>", celula)]
            if p.tipo_embalagem:
                nome.append(Paragraph(f"{p.tipo_embalagem} de {qtd_pdf(p.capacidade_embalagem)} {p.unidade}", celula_sub))
            embalagens = (
                f"~{qtd_pdf(p.num_embalagens)} {p.tipo_embalagem.lower()}"
                if p.tipo_embalagem and p.capacidade_embalagem else "–"
            )
            dados.append([
                nome,
                f"{qtd_pdf(p.quantidade_atual)} {p.unidade}",
                embalagens,
                f"{qtd_pdf(p.quantidade_minima)} {p.unidade}",
                _eur_pdf(p.valor_stock) if p.tem_preco else "sem preço",
                "Baixo" if p in baixos else "OK",
            ])
        dados.append(["Total", "", "", "", _eur_pdf(valor_total), ""])

        tabela = Table(dados, colWidths=[5.0 * cm, 2.4 * cm, 2.8 * cm, 2.2 * cm, 2.6 * cm, 1.6 * cm], repeatRows=1)
        estilo = TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E7F0E4')),
            ('TEXTCOLOR', (0, 0), (-1, 0), verde),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9.5),
            ('TEXTCOLOR', (1, 1), (-1, -1), tinta),
            ('FONTNAME', (1, 1), (1, -1), 'Helvetica-Bold'),
            ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
            ('ALIGN', (-1, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LINEBELOW', (0, 0), (-1, -1), 0.5, linha),
            # linha de total
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#E7F0E4')),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('TEXTCOLOR', (0, -1), (-1, -1), verde),
            ('FONTNAME', (4, 1), (4, -1), 'Helvetica-Bold'),
        ])
        for i, p in enumerate(produtos, start=1):
            if not p.tem_preco:
                estilo.add('TEXTCOLOR', (4, i), (4, i), colors.HexColor('#A86A12'))
                estilo.add('FONTNAME', (4, i), (4, i), 'Helvetica-Oblique')
            if p in baixos:
                estilo.add('BACKGROUND', (0, i), (-1, i), colors.HexColor('#FBE9EE'))
                estilo.add('TEXTCOLOR', (-1, i), (-1, i), framboesa)
                estilo.add('FONTNAME', (-1, i), (-1, i), 'Helvetica-Bold')
            else:
                estilo.add('TEXTCOLOR', (-1, i), (-1, i), verde)
        tabela.setStyle(estilo)
        elements.append(tabela)
    else:
        elements.append(Paragraph("Ainda não há produtos registados.", celula))

    def desenhar_rodape(canvas, doc):
        # Rodapé no fundo de cada página (não ocupa espaço no conteúdo)
        canvas.saveState()
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(cinza)
        canvas.drawCentredString(
            A4[0] / 2, 1.0 * cm,
            f"Gerado em {agora.strftime('%d/%m/%Y %H:%M')} · Quinta da Cerca · Página {doc.page}"
        )
        canvas.restoreState()

    buffer = io.BytesIO()
    SimpleDocTemplate(
        buffer, pagesize=A4, title="Inventário de stock",
        leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.8 * cm, bottomMargin=1.8 * cm
    ).build(elements, onFirstPage=desenhar_rodape, onLaterPages=desenhar_rodape)

    response = make_response(buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f"inline; filename=stock_{agora.strftime('%Y%m%d')}.pdf"
    return response

# Função para gerar PDF do relatório semanal
def _eur_pdf(valor):
    # As fontes base do PDF não têm o espaço fino; usar espaço normal
    return filtro_eur(valor).replace('\u202f', ' ')

def gerar_pdf_relatorio(inicio_semana, fim_semana, dados_semana, totais_semana, dias_semana):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=72, leftMargin=72, topMargin=72, bottomMargin=72)
    
    # Estilos
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'TitleStyle',
        parent=styles['Heading1'],
        fontSize=16,
        textColor=colors.HexColor('#2E6A3C'),  # Verde-folha
        spaceAfter=12,
        alignment=1  # Centralizado
    )
    subtitle_style = ParagraphStyle(
        'SubtitleStyle',
        parent=styles['Heading2'],
        fontSize=12,
        textColor=colors.HexColor('#1D2A1F'),
        spaceAfter=6,
        alignment=1  # Centralizado
    )
    normal_style = styles['Normal']
    
    # Elementos do documento
    elements = []
    
    # Título
    elements.append(Paragraph("Quinta da Cerca - Relatório Semanal", title_style))
    elements.append(Spacer(1, 0.5*cm))
    
    # Subtítulo com período
    periodo = f"Período: {inicio_semana.strftime('%d/%m/%Y')} a {fim_semana.strftime('%d/%m/%Y')}"
    elements.append(Paragraph(periodo, subtitle_style))
    elements.append(Spacer(1, 1*cm))
    
    # Tabela de dados
    if dados_semana:
        # Cabeçalho da tabela
        table_data = [["Nome"] + dias_semana + ["Total"]]
        
        # Dados por pessoa
        for nome, valores_por_dia in dados_semana.items():
            row = [nome]
            for dia in dias_semana:
                valor = valores_por_dia.get(dia, 0)
                row.append(_eur_pdf(valor) if valor > 0 else "-")
            row.append(_eur_pdf(totais_semana[nome]))
            table_data.append(row)
        
        # Criar tabela
        table = Table(table_data, repeatRows=1)
        
        # Estilo da tabela
        table_style = TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E7F0E4')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#1E441E')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#D8D1C1')),
        ])
        
        # Adicionar estilo alternado para as linhas
        for i in range(1, len(table_data), 2):
            table_style.add('BACKGROUND', (0, i), (-1, i), colors.HexColor('#FAF8F3'))
        
        table.setStyle(table_style)
        elements.append(table)
        
        # Resumo
        elements.append(Spacer(1, 1*cm))
        elements.append(Paragraph("Resumo por Pessoa", subtitle_style))
        elements.append(Spacer(1, 0.5*cm))
        
        # Tabela de resumo
        resumo_data = [["Nome", "Total a Receber"]]
        for nome, total in totais_semana.items():
            resumo_data.append([nome, _eur_pdf(total)])
        
        resumo_table = Table(resumo_data, repeatRows=1)
        resumo_style = TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#FBE9EE')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#1E441E')),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#D8D1C1')),
        ])
        
        for i in range(1, len(resumo_data), 2):
            resumo_style.add('BACKGROUND', (0, i), (-1, i), colors.HexColor('#FAF8F3'))
        
        resumo_table.setStyle(resumo_style)
        elements.append(resumo_table)
    else:
        elements.append(Paragraph("Nenhum registro encontrado para este período.", normal_style))
    
    # Rodapé
    elements.append(Spacer(1, 2*cm))
    footer_text = f"Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')} - Quinta da Cerca"
    elements.append(Paragraph(footer_text, ParagraphStyle(
        'Footer',
        parent=normal_style,
        fontSize=8,
        textColor=colors.gray,
        alignment=1
    )))
    
    # Construir documento
    doc.build(elements)
    buffer.seek(0)
    return buffer

# Rotas da colheita

MESES_NOMES = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
               'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']

@app.route('/colheita', methods=['GET', 'POST'])
def colheita():
    if request.method == 'POST':
        kg = ler_preco(request.form.get('kg'))  # aceita vírgula; vazio/zero -> None
        try:
            data = datetime.strptime(request.form.get('data', ''), '%Y-%m-%d').date()
        except ValueError:
            data = None
        if not kg or not data:
            flash('Indica a data e os kg colhidos.', 'danger')
            return redirect(url_for('colheita'))
        local = (request.form.get('local') or '').strip() or None
        observacao = (request.form.get('observacao') or '').strip() or None
        db.session.add(Colheita(data=data, kg=kg, local=local, observacao=observacao))
        db.session.commit()
        flash(f'Colheita registada: {filtro_qtd(kg)} kg em {data.strftime("%d/%m/%Y")}.', 'success')
        return redirect(url_for('colheita', ano=data.year))

    hoje = datetime.now().date()
    ano = request.args.get('ano', default=hoje.year, type=int)

    colheitas_ano = Colheita.query.filter(extract('year', Colheita.data) == ano) \
        .order_by(Colheita.data.desc(), Colheita.id.desc()).all()
    registos_ano = Registro.query.filter(extract('year', Registro.data) == ano).all()

    # Por mês: kg, custo de mão de obra e custo por kg
    kg_mes = defaultdict(float)
    for c in colheitas_ano:
        kg_mes[c.data.month] += c.kg
    custo_mes = defaultdict(float)
    for r in registos_ano:
        custo_mes[r.data.month] += r.valor_ganho()
    meses = []
    for m in range(1, 13):
        kg = kg_mes[m]
        meses.append({
            'mes': MESES_NOMES[m - 1],
            'kg': kg,
            'custo': custo_mes[m],
            'custo_kg': (custo_mes[m] / kg) if kg else None,
        })

    total_kg = sum(kg_mes.values())
    dias = len({c.data for c in colheitas_ano})
    # Custo por kg do ano: só conta a mão de obra dos meses em que houve colheita
    custo_meses_colheita = sum(custo_mes[m] for m in kg_mes if kg_mes[m] > 0)
    custo_kg_ano = (custo_meses_colheita / total_kg) if total_kg else None

    inicio_semana = hoje - timedelta(days=hoje.weekday())
    kg_semana = sum(c.kg for c in Colheita.query.filter(Colheita.data >= inicio_semana, Colheita.data <= hoje).all())

    por_local = defaultdict(float)
    for c in colheitas_ano:
        por_local[c.local or 'Sem local'] += c.kg

    anos = sorted({int(a) for (a,) in db.session.query(extract('year', Colheita.data)).distinct().all()} | {hoje.year}, reverse=True)
    locais = sorted({l for (l,) in db.session.query(Colheita.local).distinct().all() if l})

    return render_template('colheita.html',
                           ano=ano, anos=anos, hoje=hoje,
                           colheitas=colheitas_ano[:30],
                           n_colheitas=len(colheitas_ano),
                           meses=meses,
                           total_kg=total_kg, dias=dias,
                           media_dia=(total_kg / dias) if dias else 0,
                           custo_kg_ano=custo_kg_ano,
                           kg_semana=kg_semana,
                           por_local=sorted(por_local.items(), key=lambda x: -x[1]),
                           locais=locais)

@app.route('/colheita/eliminar/<int:id>', methods=['POST'])
def eliminar_colheita(id):
    c = Colheita.query.get_or_404(id)
    ano = c.data.year
    db.session.delete(c)
    db.session.commit()
    flash('Registo de colheita apagado.', 'success')
    return redirect(url_for('colheita', ano=ano))

# Rota principal - Página inicial com cards
@app.route('/')
def index():
    inicio_semana, fim_semana = obter_semana_atual()
    
    # Buscar registros apenas da semana atual
    registros = Registro.query.filter(
        Registro.data >= inicio_semana,
        Registro.data <= fim_semana
    ).order_by(Registro.data.desc()).all()
    
    # Esta semana
    semana = {
        'horas': sum(r.tempo_total_horas() for r in registros),
        'valor': sum(r.valor_ganho() for r in registros),
        'dias': len(set(r.data for r in registros)),
        'pessoas': len(set(r.nome for r in registros)),
    }

    # Semana passada
    inicio_passada = inicio_semana - timedelta(days=7)
    registros_passada = Registro.query.filter(
        Registro.data >= inicio_passada,
        Registro.data < inicio_semana
    ).all()
    semana_passada = {
        'horas': sum(r.tempo_total_horas() for r in registros_passada),
        'valor': sum(r.valor_ganho() for r in registros_passada),
        'pessoas': len(set(r.nome for r in registros_passada)),
    }

    # Total do ano
    ano = datetime.now().year
    registros_ano = Registro.query.filter(extract('year', Registro.data) == ano).all()
    total_ano = sum(r.valor_ganho() for r in registros_ano)

    # Semanas por pagar (últimas 6 semanas já terminadas)
    inicio_janela = inicio_semana - timedelta(weeks=6)
    registros_janela = Registro.query.filter(
        Registro.data >= inicio_janela,
        Registro.data < inicio_semana
    ).all()
    devido = defaultdict(float)
    for r in registros_janela:
        inicio = r.data - timedelta(days=r.data.weekday())
        devido[(r.nome, inicio)] += r.valor_ganho()
    pagos = {
        (p.nome, p.semana_inicio)
        for p in Pagamento.query.filter(
            Pagamento.semana_inicio >= inicio_janela,
            Pagamento.pago == True  # noqa: E712
        ).all()
    }
    por_pagar = sorted(
        [
            {'nome': nome, 'inicio': inicio, 'fim': inicio + timedelta(days=6), 'valor': valor}
            for (nome, inicio), valor in devido.items()
            if (nome, inicio) not in pagos
        ],
        key=lambda x: (x['inicio'], x['nome']),
        reverse=True
    )
    total_por_pagar = sum(p['valor'] for p in por_pagar)

    # Últimos registos
    recentes = Registro.query.order_by(Registro.data.desc(), Registro.id.desc()).limit(6).all()

    # Verificar alertas de stock baixo
    alertas_stock = []
    try:
        # Tentar buscar produtos, se a tabela existir
        produtos = Produto.query.all()
        for p in produtos:
            if p.quantidade_atual <= p.quantidade_minima:
                alertas_stock.append(p)
    except:
        pass # Tabela ainda não criada ou erro, ignorar
    
    return render_template('index.html',
                           inicio_semana=inicio_semana,
                           fim_semana=fim_semana,
                           semana=semana,
                           semana_passada=semana_passada,
                           ano=ano,
                           total_ano=total_ano,
                           por_pagar=por_pagar,
                           total_por_pagar=total_por_pagar,
                           recentes=recentes,
                           alertas_stock=alertas_stock,
                           saudacao=('Bom dia' if datetime.now().hour < 13 else 'Boa tarde' if datetime.now().hour < 20 else 'Boa noite'),
                           hoje=datetime.now().date())

# Rota para registrar horas
@app.route('/registrar-horas', methods=['GET', 'POST'])
def registrar_horas():
    if request.method == 'POST':
        # Pode vir uma pessoa ou a equipa toda (vários "nomes")
        nomes = [n.strip() for n in request.form.getlist('nomes') + [request.form.get('nome', '')]]
        nomes = list(dict.fromkeys(n for n in nomes if n))  # sem vazios nem repetidos, mantém a ordem
        data_str = request.form.get('data', '')
        try:
            horas = int(request.form.get('horas', 0) or 0)
            minutos = int(request.form.get('minutos', 0) or 0)
        except ValueError:
            horas, minutos = -1, 0

        if not nomes or not data_str:
            flash('Escolhe pelo menos uma pessoa e a data.', 'danger')
            return redirect(url_for('registrar_horas'))

        if horas < 0 or minutos < 0 or minutos > 59 or (horas == 0 and minutos == 0):
            flash('Tempo inválido! Verifica as horas e os minutos.', 'danger')
            return redirect(url_for('registrar_horas'))

        try:
            data = datetime.strptime(data_str, '%Y-%m-%d').date()
        except ValueError:
            flash('Formato de data inválido!', 'danger')
            return redirect(url_for('registrar_horas'))

        # Avisar (sem bloquear) se alguém já tinha horas nesse dia
        ja_tinham = sorted({
            r.nome for r in Registro.query.filter(Registro.data == data, Registro.nome.in_(nomes)).all()
        })

        for nome in nomes:
            db.session.add(Registro(nome=nome, data=data, horas=horas, minutos=minutos))
        db.session.commit()

        tempo = filtro_hm(horas + minutos / 60)
        if len(nomes) == 1:
            flash(f'Registado: {nomes[0]}, {tempo} em {data.strftime("%d/%m/%Y")}.', 'success')
        else:
            flash(f'Registadas {len(nomes)} pessoas com {tempo} em {data.strftime("%d/%m/%Y")}.', 'success')
        if ja_tinham:
            flash(f'Atenção: {", ".join(ja_tinham)} já tinha{"m" if len(ja_tinham) > 1 else ""} horas nesse dia. '
                  'Se foi engano, apaga o registo a mais na lista.', 'warning')
        return redirect(url_for('registrar_horas'))

    registros = Registro.query.order_by(Registro.data.desc(), Registro.id.desc()).limit(12).all()

    # Pessoas que trabalharam nos últimos 90 dias, as mais frequentes primeiro
    desde = datetime.now().date() - timedelta(days=90)
    frequentes = db.session.query(Registro.nome, db.func.count(Registro.id)) \
        .filter(Registro.data >= desde) \
        .group_by(Registro.nome).order_by(db.func.count(Registro.id).desc(), Registro.nome).all()
    nomes_recentes = [n for n, _ in frequentes]
    todos_nomes = sorted(n for (n,) in db.session.query(Registro.nome).distinct().all())

    # Equipa do último dia com registos (para repetir com um toque)
    ultimo_dia = db.session.query(db.func.max(Registro.data)).scalar()
    equipa_ultimo_dia = sorted({
        r.nome for r in Registro.query.filter(Registro.data == ultimo_dia).all()
    }) if ultimo_dia else []

    return render_template('registrar_horas.html',
                           registros=registros,
                           nomes_recentes=nomes_recentes,
                           todos_nomes=todos_nomes,
                           ultimo_dia=ultimo_dia,
                           equipa_ultimo_dia=equipa_ultimo_dia,
                           taxa_atual=taxa_horaria_para(datetime.now().year))

# Rota para calcular pagamentos
@app.route('/calcular-pagamentos')
def calcular_pagamentos():
    # Obter ano do filtro ou usar ano atual
    ano_atual = datetime.now().year
    ano_filtro = request.args.get('ano', default=ano_atual, type=int)
    
    # Buscar registros do ano selecionado para exibição
    # Usando extract para filtrar pelo ano da data
    registros = Registro.query.filter(
        extract('year', Registro.data) == ano_filtro
    ).order_by(Registro.data.desc()).all()
    
    # Calcular totais por pessoa, total geral e gastos mensais
    totais_por_pessoa = {}
    gastos_mensais = defaultdict(float)
    total_geral_ano = 0
    
    for registro in registros:
        if registro.nome not in totais_por_pessoa:
            totais_por_pessoa[registro.nome] = 0
        valor = registro.valor_ganho()
        totais_por_pessoa[registro.nome] += valor
        total_geral_ano += valor
        
        # Agrupar por mês
        mes = registro.data.month
        gastos_mensais[mes] += valor
    
    # Formatar gastos mensais para o template (garantir que todos os meses existem)
    meses_nomes = [
        'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
        'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'
    ]
    gastos_mensais_formatados = []
    for i in range(1, 13):
        gastos_mensais_formatados.append({
            'mes': meses_nomes[i-1],
            'valor': round(gastos_mensais[i], 2)
        })
    
    # Obter anos disponíveis dinamicamente da base de dados
    anos_query = db.session.query(extract('year', Registro.data)).distinct().all()
    anos_disponiveis = [int(ano[0]) for ano in anos_query]
    
    # Garantir que o ano atual e o próximo estejam na lista
    ano_atual_real = datetime.now().year
    if ano_atual_real not in anos_disponiveis:
        anos_disponiveis.append(ano_atual_real)
    if (ano_atual_real + 1) not in anos_disponiveis:
        anos_disponiveis.append(ano_atual_real + 1)
    
    # Ordenar decrescente (mais recente primeiro)
    anos_disponiveis = sorted(list(set(anos_disponiveis)), reverse=True)
    
    return render_template('calcular_pagamentos.html', 
                          registros=registros, 
                          totais_por_pessoa=totais_por_pessoa,
                          total_geral_ano=total_geral_ano,
                          gastos_mensais=gastos_mensais_formatados,
                          ano_selecionado=ano_filtro,
                          anos_disponiveis=anos_disponiveis)

# Rota para excluir um registro
@app.route('/excluir/<int:id>', methods=['POST'])
def excluir(id):
    registro = Registro.query.get_or_404(id)
    db.session.delete(registro)
    db.session.commit()
    flash('Registro excluído com sucesso!', 'success')
    
    # Verificar de qual página veio a solicitação para redirecionar corretamente
    referrer = request.referrer
    if referrer and 'registrar-horas' in referrer:
        return redirect(url_for('registrar_horas'))
    elif referrer and 'calcular-pagamentos' in referrer:
        return redirect(url_for('calcular_pagamentos'))
    elif referrer and 'relatorio-semanal' in referrer:
        return redirect(url_for('relatorio_semanal'))
    else:
        return redirect(url_for('index'))

# Rota para relatório semanal
@app.route('/relatorio-semanal')
def relatorio_semanal():
    # Obter parâmetros de data da semana (opcional)
    data_str = request.args.get('data')
    
    if data_str:
        try:
            data_ref = datetime.strptime(data_str, '%Y-%m-%d').date()
        except ValueError:
            flash('Formato de data inválido!', 'danger')
            return redirect(url_for('relatorio_semanal'))
    else:
        data_ref = datetime.now().date()
    
    # Calcular início e fim da semana
    inicio_semana = data_ref - timedelta(days=data_ref.weekday())
    fim_semana = inicio_semana + timedelta(days=6)
    
    # Obter dados da semana
    dados_semana, totais_semana, dias_semana = obter_dados_semana(inicio_semana, fim_semana)
    
    # Calcular semana anterior e próxima
    semana_anterior = inicio_semana - timedelta(days=7)
    proxima_semana = inicio_semana + timedelta(days=7)
    
    # Obter informações de pagamentos
    pagamentos = {}
    for nome in totais_semana.keys():
        pagamento = Pagamento.query.filter_by(
            nome=nome,
            semana_inicio=inicio_semana,
            semana_fim=fim_semana
        ).first()
        if pagamento:
            pagamentos[nome] = pagamento
    
    return render_template('relatorio_semanal.html', 
                           dados_semana=dados_semana,
                           totais_semana=totais_semana,
                           dias_semana=dias_semana,
                           inicio_semana=inicio_semana,
                           fim_semana=fim_semana,
                           semana_anterior=semana_anterior,
                           proxima_semana=proxima_semana,
                           pagamentos=pagamentos)

# Nova rota para marcar/desmarcar pagamentos
@app.route('/marcar-pagamento', methods=['POST'])
def marcar_pagamento():
    nome = request.form.get('nome')
    semana_inicio_str = request.form.get('semana_inicio')
    semana_fim_str = request.form.get('semana_fim')
    valor = float(request.form.get('valor'))
    acao = request.form.get('acao')
    redirect_url = request.form.get('redirect_url')
    
    # Converter strings de data para objetos date
    semana_inicio = datetime.strptime(semana_inicio_str, '%Y-%m-%d').date()
    semana_fim = datetime.strptime(semana_fim_str, '%Y-%m-%d').date()
    
    # Buscar pagamento existente
    pagamento = Pagamento.query.filter_by(
        nome=nome,
        semana_inicio=semana_inicio,
        semana_fim=semana_fim
    ).first()
    
    if acao == 'marcar':
        if not pagamento:
            # Criar novo registro de pagamento
            pagamento = Pagamento(
                nome=nome,
                semana_inicio=semana_inicio,
                semana_fim=semana_fim,
                valor=valor,
                pago=True,
                data_pagamento=datetime.now().date()
            )
            db.session.add(pagamento)
            flash(f'Pagamento de {nome} marcado como pago!', 'success')
        else:
            # Atualizar pagamento existente
            pagamento.pago = True
            pagamento.data_pagamento = datetime.now().date()
            flash(f'Pagamento de {nome} atualizado como pago!', 'success')
    
    elif acao == 'desmarcar':
        if pagamento:
            pagamento.pago = False
            pagamento.data_pagamento = None
            flash(f'Pagamento de {nome} desmarcado!', 'warning')
    
    db.session.commit()
    
    # Redirecionar de volta para a página de relatório
    if redirect_url:
        return redirect(redirect_url)
    return redirect(url_for('relatorio_semanal'))

# Rota para relatório semanal individual
@app.route('/relatorio-semanal/<string:nome>')
def relatorio_semanal_individual(nome):
    # Obter parâmetros de data da semana (opcional)
    data_str = request.args.get('data')
    
    if data_str:
        try:
            data_ref = datetime.strptime(data_str, '%Y-%m-%d').date()
        except ValueError:
            flash('Formato de data inválido!', 'danger')
            return redirect(url_for('relatorio_semanal'))
    else:
        data_ref = datetime.now().date()
    
    # Calcular início e fim da semana
    inicio_semana = data_ref - timedelta(days=data_ref.weekday())
    fim_semana = inicio_semana + timedelta(days=6)
    
    # Obter dados da semana para o funcionário específico
    registros = Registro.query.filter(Registro.nome == nome, Registro.data >= inicio_semana, Registro.data <= fim_semana).all()
    totais = sum([registro.valor_ganho() for registro in registros])
    
    return render_template('relatorio_semanal_individual.html', 
                           registros=registros,
                           totais=totais,
                           nome=nome,
                           inicio_semana=inicio_semana,
                           fim_semana=fim_semana)

# Rota para exportar relatório semanal em PDF
@app.route('/exportar-pdf')
def exportar_pdf():
    # Obter parâmetros de data da semana (opcional)
    data_str = request.args.get('data')
    
    if data_str:
        try:
            data_ref = datetime.strptime(data_str, '%Y-%m-%d').date()
        except ValueError:
            flash('Formato de data inválido!', 'danger')
            return redirect(url_for('relatorio_semanal'))
    else:
        data_ref = datetime.now().date()
    
    # Calcular início e fim da semana
    inicio_semana = data_ref - timedelta(days=data_ref.weekday())
    fim_semana = inicio_semana + timedelta(days=6)
    
    # Obter dados da semana
    dados_semana, totais_semana, dias_semana = obter_dados_semana(inicio_semana, fim_semana)
    
    # Gerar PDF
    pdf_buffer = gerar_pdf_relatorio(inicio_semana, fim_semana, dados_semana, totais_semana, dias_semana)
    
    # Nome do arquivo
    nome_arquivo = f"relatorio_semanal_{inicio_semana.strftime('%Y%m%d')}_{fim_semana.strftime('%Y%m%d')}.pdf"
    
    # Retornar o PDF como resposta
    response = make_response(pdf_buffer.getvalue())
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = f'attachment; filename={nome_arquivo}'
    
    return response

# Inicializar o banco de dados
with app.app_context():
    db.create_all()
    # Acrescentar colunas novas a tabelas que já existiam (create_all não o faz)
    from sqlalchemy import inspect, text
    colunas_produto = {c['name'] for c in inspect(db.engine).get_columns('produto')}
    if 'preco_embalagem' not in colunas_produto:
        with db.engine.begin() as conn:
            conn.execute(text('ALTER TABLE produto ADD COLUMN preco_embalagem FLOAT'))

if __name__ == '__main__':
    import sys
    if '--https' in sys.argv:
        # Versão segura para o telemóvel (ex.: https://Franciscos-MacBook-Air.local:8443)
        pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'certificados')
        app.run(debug=False, host='0.0.0.0', port=8443,
                ssl_context=(os.path.join(pasta, 'quinta.crt'), os.path.join(pasta, 'quinta.key')))
    else:
        app.run(debug=True, host='0.0.0.0', port=8080)
