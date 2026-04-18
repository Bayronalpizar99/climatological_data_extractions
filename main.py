import os
import pandas as pd
from datetime import datetime
import firebase_admin
from firebase_admin import credentials, firestore
from flask import Flask
import utils.transport
import utils.session
app = Flask(__name__)

try:
    cred = credentials.ApplicationDefault()
    firebase_admin.initialize_app(cred)
except ValueError:
    print("ADVERTENCIA: No se pudo inicializar Firebase Admin SDK. ¿Ejecutando localmente sin credenciales?")
    pass

db = firestore.client()
# ---------------------------------

@app.route('/')
def ejecutar_extraccion():
    """
    Función principal que se ejecuta cuando Cloud Run recibe una petición.
    """
    # URL de la tabla de Sta. Clara
    url = "https://www.imn.ac.cr/especial/tablas/staclara.html"

    try:
        tablas = pd.read_html(url)
        print(f"Se encontraron {len(tablas)} tablas en la página.")
    except Exception as e:
        print(f"Error al leer la URL: {e}")
        return f"Error al leer la URL: {e}", 500

    tabla_actuales = None
    tabla_horarios = None
    tabla_meteo = None

    for tabla in tablas:
        column_str = "".join(str(col) for col in tabla.columns)
        if any(col in column_str for col in ['Vmax', 'SUM_lluv', 'LLUV_ayer']):
            tabla_actuales = tabla.copy()
            print("-> Identificada como tabla de DATOS ACTUALES")
        elif any(col in column_str for col in ['HR', 'Velocidad', 'Td']):
            tabla_meteo = tabla.copy()
            print("-> Identificada como tabla de DATOS METEOROLÓGICOS (HR/Viento)")
        elif len(tabla) > 5:
            tabla_horarios = tabla.copy()
            print("-> Identificada como tabla de HORARIOS")

    timestamp_extraccion = datetime.now()

    # Procesar tabla meteorológica (HR, Velocidad, Td)
    meteo_extra = {}
    if tabla_meteo is not None:
        tabla_meteo.columns = [str(c).strip() for c in tabla_meteo.columns]
        fila_meteo = tabla_meteo.to_dict('records')[0]
        # Los valores numéricos están en centésimas (e.g. 7221 → 72.21%)
        # por el mismo problema de comma-decimal que afecta a Lluvia y Temp
        campos_numericos_meteo = ['HR', 'Velocidad', 'Td', 'Temp', 'Sens termica', 'Sens_termica', 'Sens térmica', 'Direccion']
        for campo in campos_numericos_meteo:
            if campo in fila_meteo:
                try:
                    fila_meteo[campo] = round(float(fila_meteo[campo]) / 100, 2)
                except (ValueError, TypeError):
                    pass  # Dejar el valor original si no es numérico
        meteo_extra = {k: v for k, v in fila_meteo.items() if k != 'Fecha'}
        print(f"Datos meteorológicos extras capturados: HR={meteo_extra.get('HR')}, Velocidad={meteo_extra.get('Velocidad')}")

    # Procesar y guardar tabla de datos actuales
    if tabla_actuales is not None:
        tabla_actuales.columns = [str(c).strip() for c in tabla_actuales.columns]
        datos_actuales_dict = tabla_actuales.to_dict('records')[0]
        datos_actuales_dict['timestamp_extraccion'] = timestamp_extraccion
        # Incorporar datos meteorológicos adicionales (HR, Velocidad, Td) si están disponibles
        if meteo_extra:
            datos_actuales_dict.update(meteo_extra)
        doc_id = timestamp_extraccion.strftime('%Y-%m-%d_%H-%M-%S')
        db.collection('datos_actuales').document(doc_id).set(datos_actuales_dict)
        print(f"Guardados datos actuales en Firestore con ID: {doc_id}")

    # Procesar y guardar tabla de horarios
    if tabla_horarios is not None:
        tabla_horarios.columns = [str(c).strip() for c in tabla_horarios.columns]
        if 'Temp' in tabla_horarios.columns:
            tabla_horarios["Temp"] = pd.to_numeric(tabla_horarios["Temp"], errors='coerce') / 100
        
        for index, row in tabla_horarios.iterrows():
            dato_horario_dict = row.to_dict()
            dato_horario_dict['timestamp_extraccion_lote'] = timestamp_extraccion
            
            # Usar la columna 'Fecha' si existe, o 'Hora' como fallback
            if 'Fecha' in dato_horario_dict:
                 fecha_celda = str(dato_horario_dict['Fecha']).replace('/', '-').replace(' ', '_').replace(':', '-')
                 doc_id = f"horario_{fecha_celda}"
            else:
                 # Fallback al comportamiento anterior si la tabla cambia de formato
                 hora_registro = str(row.get('Hora', index))
                 doc_id = timestamp_extraccion.strftime('%Y-%m-%d') + f"_{hora_registro}"
            
            db.collection('datos_horarios').document(doc_id).set(dato_horario_dict, merge=True)
        print(f"Guardados {len(tabla_horarios)} registros horarios en Firestore.")

    print("Extracción completada exitosamente.")
    return "OK", 200

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))