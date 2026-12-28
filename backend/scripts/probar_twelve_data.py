
import httpx
from getpass import getpass


def main():
    api_key = getpass("API Key de Twelve Data: ").strip()

    if not api_key:
        print("Debes ingresar una clave API.")
        return

    url = "https://api.twelvedata.com/time_series"

    params = {
        "symbol": "AAPL",
        "interval": "1day",
        "outputsize": 5,
        "apikey": api_key
    }

    try:
        response = httpx.get(
            url,
            params=params,
            timeout=20
        )

        response.raise_for_status()
        data = response.json()

        if data.get("status") != "ok":
            print("Consulta rechazada por Twelve Data.")
            print("Codigo:", data.get("code"))
            return

        print("\nConexion exitosa con Twelve Data")
        print("Activo:", data["meta"]["symbol"])
        print("Moneda:", data["meta"].get("currency"))
        print("\nHistorial del mercado:")

        for candle in data["values"]:
            print(
                f"\nFecha: {candle['datetime']}"
                f"\nApertura: {candle['open']}"
                f"\nMaximo: {candle['high']}"
                f"\nMinimo: {candle['low']}"
                f"\nCierre: {candle['close']}"
                f"\nVolumen: {candle.get('volume', 'N/A')}"
            )

    except httpx.HTTPStatusError as error:
        print("Error HTTP:", error.response.status_code)

    except httpx.RequestError:
        print("Error de conexion con el proveedor.")

    except (ValueError, KeyError, TypeError):
        print("Respuesta inesperada de la API.")


if __name__ == "__main__":
    main()
