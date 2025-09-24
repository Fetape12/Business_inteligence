from office365.sharepoint.client_context import ClientContext
from office365.runtime.auth.authentication_context import AuthenticationContext
from io import BytesIO
import os
import zipfile

class SharePointClient:
    def __init__(self, site_url, username, password):
        """
        Classe para interagir com o SharePoint e realizar operações comuns de arquivos, como listar, baixar e
        fazer upload de arquivos.

        QUANDO FOR NECESSÁRIO ACESSAR ALGUMA PASTA, DEVE-SE COLOCAR "/Comercializadora/Geral/...",
        POR EXEMPLO: "/Comercializadora/Geral/_PORTFÓLIO"

        """
        self.site_url = site_url
        self.username = username
        self.password = password
        self.ctx = self._autenticar()

    def _autenticar(self):
        ctx_auth = AuthenticationContext(self.site_url)
        if ctx_auth.acquire_token_for_user(self.username, self.password):
            return ClientContext(self.site_url, ctx_auth)
        else:
            raise Exception("Erro de autenticação. Verifique as credenciais.")

    def listar_arquivos(self, pasta_url):
        """
        Lista todos os arquivos em uma pasta especificada no SharePoint.

        Args:
            pasta_url (str): Caminho relativo da pasta no SharePoint.

        Returns:
            list: Lista de arquivos na pasta.
        """
        folder = self.ctx.web.get_folder_by_server_relative_url(pasta_url)
        files = folder.files
        self.ctx.load(files)
        self.ctx.execute_query()

        arquivos = []
        for file in files:
            arquivos.append({
                "nome": file.properties["Name"],
                "url": file.properties["ServerRelativeUrl"]
            })
        return arquivos

    def baixar_arquivo(self, file_url, caminho_local):
        """
        Baixa um arquivo de um caminho no SharePoint para um caminho local.

        Args:
            file_url (str): Caminho completo do arquivo no SharePoint.
            caminho_local (str): Caminho local para salvar o arquivo.
        """
        file = self.ctx.web.get_file_by_server_relative_url(file_url)
        file_object = BytesIO()
        file.download(file_object).execute_query()

        with open(caminho_local, "wb") as local_file:
            local_file.write(file_object.getbuffer())
        print(f"Arquivo salvo em: {caminho_local}")

    def upload_arquivo(self, caminho_local, pasta_url):
        """
        Faz upload de um arquivo local para uma pasta no SharePoint.

        Args:
            caminho_local (str): Caminho do arquivo no sistema local.
            pasta_url (str): Caminho relativo da pasta no SharePoint.
        """
        with open(caminho_local, "rb") as arquivo:
            arquivo_bytes = arquivo.read()
            folder = self.ctx.web.get_folder_by_server_relative_url(pasta_url)
            folder.upload_file(os.path.basename(caminho_local), arquivo_bytes).execute_query()
        print(f"Arquivo '{caminho_local}' enviado para '{pasta_url}'")

    # def mover_arquivo(self, origem_url, destino_url):
    #     """
    #     Move um arquivo de uma pasta para outra no SharePoint.

    #     Args:
    #         origem_url (str): Caminho completo do arquivo de origem.
    #         destino_url (str): Caminho completo do destino.
    #     """
    #     file = self.ctx.web.get_file_by_server_relative_url(origem_url)
    #     file.move_to(destino_url, 1).execute_query()
    #     print(f"Arquivo movido de '{origem_url}' para '{destino_url}'")

    # def copiar_arquivo(self, origem_url, destino_url):
    #     """
    #     Copia um arquivo de uma pasta para outra no SharePoint.

    #     Args:
    #         origem_url (str): Caminho completo do arquivo de origem.
    #         destino_url (str): Caminho completo do destino.
    #     """
    #     file = self.ctx.web.get_file_by_server_relative_url(origem_url)
    #     file.copy_to(destino_url).execute_query()
    #     print(f"Arquivo copiado de '{origem_url}' para '{destino_url}'")

    # def deletar_arquivo(self, file_url):
    #     """
    #     Deleta um arquivo especificado no SharePoint.

    #     Args:
    #         file_url (str): Caminho completo do arquivo no SharePoint.
    #     """
    #     file = self.ctx.web.get_file_by_server_relative_url(file_url)
    #     file.delete_object().execute_query()
    #     print(f"Arquivo '{file_url}' deletado")

    def listar_pastas(self, pasta_url):
        """
        Lista todas as pastas em uma pasta especificada no SharePoint.

        Args:
            pasta_url (str): Caminho relativo da pasta no SharePoint.

        Returns:
            list: Lista de subpastas na pasta.
        """
        folder = self.ctx.web.get_folder_by_server_relative_url(pasta_url)
        subfolders = folder.folders
        self.ctx.load(subfolders)
        self.ctx.execute_query()

        pastas = []
        for subfolder in subfolders:
            pastas.append(subfolder.properties["Name"])
        return pastas

    def buscar_arquivo_por_nome(self, pasta_url, nome_arquivo):
        """
        Busca um arquivo por nome em uma pasta específica.

        Args:
            pasta_url (str): Caminho relativo da pasta no SharePoint.
            nome_arquivo (str): Nome do arquivo que deseja buscar.

        Returns:
            dict or None: Dicionário com nome e URL do arquivo encontrado ou None se não for encontrado.
        """
        folder = self.ctx.web.get_folder_by_server_relative_url(pasta_url)
        files = folder.files
        self.ctx.load(files)
        self.ctx.execute_query()

        for file in files:
            if file.properties["Name"] == nome_arquivo:
                return {"nome": file.properties["Name"], "url": file.properties["ServerRelativeUrl"]}
        return None

    def baixar_pasta_como_zip(self, pasta_url, caminho_local_zip):
        """
        Baixa todos os arquivos em uma pasta e salva como ZIP local.

        Args:
            pasta_url (str): Caminho relativo da pasta no SharePoint.
            caminho_local_zip (str): Caminho local para salvar o ZIP.
        """
        folder = self.ctx.web.get_folder_by_server_relative_url(pasta_url)
        files = folder.files
        self.ctx.load(files)
        self.ctx.execute_query()

        with zipfile.ZipFile(caminho_local_zip, 'w') as zipf:
            for file in files:
                file_object = BytesIO()
                file.download(file_object).execute_query()
                file_object.seek(0)
                zipf.writestr(file.properties["Name"], file_object.read())
        print(f"Arquivos da pasta '{pasta_url}' salvos em '{caminho_local_zip}'")

    def baixar_pasta(self, pasta_url, caminho_pasta):
        """
        Baixa todos os arquivos em uma pasta e salva como ZIP local e extrai o ZIP.

        Args:
            pasta_url (str): Caminho relativo da pasta no SharePoint.
            caminho_local_zip (str): Caminho local para salvar o ZIP temporário.
            caminho_extracao (str): Caminho local para extrair os arquivos.
        """
        # Chama a função para baixar a pasta como ZIP
        caminho_zip = f"{caminho_pasta}.zip"
        self.baixar_pasta_como_zip(pasta_url, caminho_zip)

        # Extrair o ZIP no local desejado
        with zipfile.ZipFile(caminho_zip, 'r') as zip_ref:
            zip_ref.extractall(caminho_pasta)
        print(f"Arquivos extraídos para '{caminho_pasta}'")

        # Remover o arquivo ZIP, se não for necessário
        os.remove(caminho_zip)

    def obter_propriedades_arquivo(self, file_url):
        """
        Obtém propriedades de um arquivo no SharePoint.

        Args:
            file_url (str): Caminho completo do arquivo no SharePoint.

        Returns:
            dict: Dicionário com propriedades do arquivo.
        """
        file = self.ctx.web.get_file_by_server_relative_url(file_url)
        self.ctx.load(file)
        self.ctx.execute_query()

        return file.properties
