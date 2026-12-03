from extensions import db
from datetime import datetime

class Registro(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    data = db.Column(db.Date, nullable=False)
    horas = db.Column(db.Integer, nullable=False)
    minutos = db.Column(db.Integer, nullable=False)
    
    def tempo_total_horas(self):
        """Retorna o tempo total em horas (incluindo fração de minutos)"""
        return self.horas + (self.minutos / 60)
    
    def valor_ganho(self):
        """Calcula o valor ganho com base no tempo trabalhado e na taxa horária"""
        # Taxa de 4.5€ para registros até 2025, 5€ a partir de 2026
        if self.data and self.data.year >= 2026:
            taxa_horaria = 5.0
        else:
            taxa_horaria = 4.5
        return round(self.tempo_total_horas() * taxa_horaria, 2)

class Pagamento(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    semana_inicio = db.Column(db.Date, nullable=False)
    semana_fim = db.Column(db.Date, nullable=False)
    valor = db.Column(db.Float, nullable=False)
    pago = db.Column(db.Boolean, default=False)
    data_pagamento = db.Column(db.Date, nullable=True)
    
    def __init__(self, nome, semana_inicio, semana_fim, valor, pago=False, data_pagamento=None):
        self.nome = nome
        self.semana_inicio = semana_inicio
        self.semana_fim = semana_fim
        self.valor = valor
        self.pago = pago
        self.data_pagamento = data_pagamento

class Produto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(100), nullable=False)
    quantidade_atual = db.Column(db.Float, default=0.0)
    unidade = db.Column(db.String(20), nullable=False)  # L, kg, un, etc.
    quantidade_minima = db.Column(db.Float, default=0.0) # Nível de alerta
    
    # Detalhes da embalagem
    tipo_embalagem = db.Column(db.String(50), nullable=True) # Ex: Saco, Pote, Bidão
    capacidade_embalagem = db.Column(db.Float, default=1.0) # Ex: 25.0 (para um saco de 25kg)
    preco_embalagem = db.Column(db.Float, nullable=True) # Preço de cada embalagem em € (opcional)

    # Relação com movimentos/consumos
    consumos = db.relationship('Consumo', backref='produto', lazy=True)

    @property
    def num_embalagens(self):
        """Retorna o número aproximado de embalagens com base na quantidade atual"""
        if self.capacidade_embalagem and self.capacidade_embalagem > 0:
            return round(self.quantidade_atual / self.capacidade_embalagem, 2)
        return self.quantidade_atual

    @property
    def tem_preco(self):
        return self.preco_embalagem is not None and self.preco_embalagem > 0

    @property
    def preco_unidade(self):
        """Preço por kg/L/un, a partir do preço da embalagem"""
        if not self.tem_preco:
            return None
        capacidade = self.capacidade_embalagem if self.capacidade_embalagem and self.capacidade_embalagem > 0 else 1.0
        return self.preco_embalagem / capacidade

    @property
    def valor_stock(self):
        """Quanto vale o que está em stock (None se não tiver preço)"""
        if not self.tem_preco:
            return None
        return round(max(self.quantidade_atual or 0, 0) * self.preco_unidade, 2)

class Colheita(db.Model):
    """Quilos de framboesa colhidos num dia (opcionalmente por local)."""
    id = db.Column(db.Integer, primary_key=True)
    data = db.Column(db.Date, nullable=False)
    kg = db.Column(db.Float, nullable=False)
    local = db.Column(db.String(100), nullable=True)       # Ex: Estufa 1
    observacao = db.Column(db.String(200), nullable=True)

class Consumo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    produto_id = db.Column(db.Integer, db.ForeignKey('produto.id'), nullable=False)
    data = db.Column(db.Date, nullable=False, default=datetime.utcnow)
    quantidade = db.Column(db.Float, nullable=False)
    tipo = db.Column(db.String(20), default='saida') # 'entrada' (compra) ou 'saida' (uso)
    observacao = db.Column(db.String(200), nullable=True)
