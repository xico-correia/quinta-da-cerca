
from app import app, db
from models import Registro
from sqlalchemy import extract
from collections import defaultdict

def analyze_hours():
    with app.app_context():
        registros = Registro.query.all()
        
        # Dicionário para armazenar totais: nome -> ano -> horas
        stats = defaultdict(lambda: defaultdict(float))
        
        for r in registros:
            ano = r.data.year
            horas_decimais = r.horas + (r.minutos / 60.0)
            stats[r.nome][ano] += horas_decimais
            stats[r.nome]['Total'] += horas_decimais

        print("\n" + "="*60)
        print(f"{'NOME':<25} | {'ANO':<6} | {'HORAS TOTAIS':<15}")
        print("="*60)
        
        # Ordenar por nome
        for nome in sorted(stats.keys()):
            # Mostrar detalhe por ano
            anos = sorted([k for k in stats[nome].keys() if k != 'Total'])
            for ano in anos:
                total = stats[nome][ano]
                horas = int(total)
                minutos = int((total - horas) * 60)
                print(f"{nome:<25} | {ano:<6} | {horas}h {minutos}m ({total:.2f})")
            
            # Mostrar total geral se houver mais de um ano
            if len(anos) > 1:
                total_geral = stats[nome]['Total']
                h_geral = int(total_geral)
                m_geral = int((total_geral - h_geral) * 60)
                print(f"{nome:<25} | {'ALL':<6} | {h_geral}h {m_geral}m ({total_geral:.2f})")
            
            print("-" * 60)

if __name__ == "__main__":
    analyze_hours()
