
import os
import sqlite3
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv
from datetime import datetime

# Carregar variáveis de ambiente
load_dotenv()

# Configurações do PostgreSQL
pg_dbname = os.getenv('DB_NAME')
pg_user = os.getenv('DB_USER')
pg_password = os.getenv('DB_PASSWORD')
pg_host = os.getenv('DB_HOST', 'localhost')
pg_port = os.getenv('DB_PORT', '5432')

# Caminho para o SQLite antigo
sqlite_db_path = os.path.join(os.path.dirname(__file__), 'registros.db')

def migrate_data():
    print(f"Iniciando migração de {sqlite_db_path} para PostgreSQL...")
    
    if not os.path.exists(sqlite_db_path):
        print("Erro: Arquivo registros.db não encontrado!")
        return

    # Conectar ao SQLite
    try:
        sqlite_conn = sqlite3.connect(sqlite_db_path)
        sqlite_cursor = sqlite_conn.cursor()
    except Exception as e:
        print(f"Erro ao conectar ao SQLite: {e}")
        return

    # Conectar ao PostgreSQL
    try:
        pg_conn = psycopg2.connect(
            dbname=pg_dbname,
            user=pg_user,
            password=pg_password,
            host=pg_host,
            port=pg_port
        )
        pg_cursor = pg_conn.cursor()
    except Exception as e:
        print(f"Erro ao conectar ao PostgreSQL: {e}")
        print("Verifique se as credenciais no .env estão corretas e se a base de dados existe.")
        sqlite_conn.close()
        return

    # 1. Migrar Tabela 'registro'
    print("\nMigrando tabela 'registro'...")
    try:
        sqlite_cursor.execute("SELECT nome, data, horas, minutos FROM registro")
        registros = sqlite_cursor.fetchall()
        
        if registros:
            query = "INSERT INTO registro (nome, data, horas, minutos) VALUES %s"
            execute_values(pg_cursor, query, registros)
            print(f"Sucesso: {len(registros)} registros migrados.")
        else:
            print("Aviso: Nenhum registro encontrado no SQLite.")
            
    except Exception as e:
        print(f"Erro ao migrar tabela 'registro': {e}")

    # 2. Migrar Tabela 'pagamento'
    print("\nMigrando tabela 'pagamento'...")
    try:
        # Verificar se a tabela existe no SQLite (pode não existir em versões antigas)
        sqlite_cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='pagamento'")
        if sqlite_cursor.fetchone():
            sqlite_cursor.execute("SELECT nome, semana_inicio, semana_fim, valor, pago, data_pagamento FROM pagamento")
            pagamentos = sqlite_cursor.fetchall()
            
            if pagamentos:
                # Converter dados para formato compatível com PostgreSQL
                pagamentos_convertidos = []
                for p in pagamentos:
                    nome, s_inicio, s_fim, valor, pago, d_pagamento = p
                    # Converter 0/1 para True/False explicitamente
                    pago_bool = bool(pago)
                    pagamentos_convertidos.append((nome, s_inicio, s_fim, valor, pago_bool, d_pagamento))

                query = "INSERT INTO pagamento (nome, semana_inicio, semana_fim, valor, pago, data_pagamento) VALUES %s"
                execute_values(pg_cursor, query, pagamentos_convertidos)
                print(f"Sucesso: {len(pagamentos)} pagamentos migrados.")
            else:
                print("Aviso: Tabela 'pagamento' existe mas está vazia.")
        else:
            print("Aviso: Tabela 'pagamento' não encontrada no SQLite.")

    except Exception as e:
        print(f"Erro ao migrar tabela 'pagamento': {e}")

    # Finalizar
    pg_conn.commit()
    sqlite_conn.close()
    pg_conn.close()
    print("\nMigração concluída com sucesso!")

if __name__ == "__main__":
    migrate_data()
