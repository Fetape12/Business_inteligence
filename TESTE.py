from ecmwf.datastores import Client

# Inicializa o cliente
client = Client()

print("🔐 Autenticando com ECMWF Data Store...")
auth_status = client.check_authentication()
print(f"Status de autenticação: {auth_status}\n")

# Lista todas as coleções disponíveis (paginado)
print("📦 Listando coleções disponíveis...\n")

collections = client.get_collections(sortby="update")
era5_collections = []

while collections is not None:
    # O método atual usa .items, não .collections
    for col in collections.items:
        # Filtra apenas coleções ERA5 single e pressure levels
        if (
            "era5" in col.id.lower()
            and (
                "single" in col.id.lower()
                or "pressure" in col.id.lower()
            )
        ):
            era5_collections.append(col)

    # Verifica se há próxima página
    if hasattr(collections, "next") and collections.next is not None:
        collections = collections.next
    else:
        break

# Exibe os resultados
print("=== Coleções ERA5 encontradas ===\n")
for col in era5_collections:
    print(f"🗂️  ID: {col.id}")
    print(f"📖  Título: {col.title}")
    print(f"🕓  Última atualização: {col.updated_at}")
    print("-" * 60)

print(f"\nTotal de coleções ERA5 encontradas: {len(era5_collections)}")
