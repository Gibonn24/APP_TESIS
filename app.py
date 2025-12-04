from flask import Flask, render_template, request, redirect, url_for, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename
import os
from datetime import datetime

app = Flask(__name__)

# --- CONFIGURACIÓN ---
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'static', 'uploads')

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'tesis_vag.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

db = SQLAlchemy(app)

# --- MODELO ---
class Medicion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    paciente_id = db.Column(db.String(50), nullable=False)
    edad = db.Column(db.Integer)
    frecuencia = db.Column(db.Float)
    rms = db.Column(db.Float)
    duracion = db.Column(db.Float)
    angulo = db.Column(db.Float)
    clasificacion = db.Column(db.String(50))
    notas = db.Column(db.Text)
    espectrograma = db.Column(db.String(100))
    fecha_creacion = db.Column(db.DateTime, default=datetime.utcnow)

    # Nuevos campos relacionados a la flexión de rodilla
    flex_flag = db.Column(db.Integer)       # 1 = toma válida, 0 = no válida, None = sin dato
    estado_flexion = db.Column(db.String(50))  # Texto descriptivo opcional


with app.app_context():
    db.create_all()

# --- RUTAS DE INTERFAZ WEB ---

@app.route('/')
def dashboard():
    # Conteos para las tarjetas principales (clasificación ML)
    total = Medicion.query.count()
    alerta = Medicion.query.filter_by(clasificacion='Alerta').count()
    no_alerta = Medicion.query.filter_by(clasificacion='No alerta').count()

    # Datos crudos para los gráficos (ángulo, rms, clasificacion)
    datos = Medicion.query.all()

    return render_template(
        'dashboard.html',
        total=total,
        alerta=alerta,
        no_alerta=no_alerta,
        datos=datos
    )


@app.route('/agregar', methods=['GET', 'POST'])
def agregar():
    """
    Formulario manual. Para simplificar, NO obligamos a llenar flex_flag ni estado_flexion;
    esos se usan sobre todo cuando el registro viene automático del ESP32.
    """
    if request.method == 'POST':
        file = request.files.get('espectrograma')
        filename = None
        if file and file.filename != '':
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

        nueva = Medicion(
            paciente_id=request.form['pacienteId'],
            edad=int(request.form['edad']),
            frecuencia=float(request.form['frecuencia']),
            rms=float(request.form['rms']),
            duracion=float(request.form['duracion']),
            angulo=float(request.form['angulo']),
            clasificacion=request.form['clasificacion'],
            notas=request.form['notas'],
            espectrograma=filename
            # flex_flag y estado_flexion se dejan en None cuando se crea manualmente
        )

        db.session.add(nueva)
        db.session.commit()
        return redirect(url_for('historial'))

    return render_template('agregar.html', editando=False, reg=None)


@app.route('/historial')
def historial():
    registros = Medicion.query.order_by(Medicion.fecha_creacion.desc()).all()
    return render_template('historial.html', registros=registros)


@app.route('/detalle/<int:id>')
def detalle(id):
    registro = Medicion.query.get_or_404(id)
    return render_template('detalle.html', reg=registro)


@app.route('/editar/<int:id>', methods=['GET', 'POST'])
def editar(id):
    registro = Medicion.query.get_or_404(id)

    if request.method == 'POST':
        registro.paciente_id = request.form['pacienteId']
        registro.edad = int(request.form['edad'])
        registro.frecuencia = float(request.form['frecuencia'])
        registro.rms = float(request.form['rms'])
        registro.duracion = float(request.form['duracion'])
        registro.angulo = float(request.form['angulo'])
        registro.clasificacion = request.form['clasificacion']
        registro.notas = request.form['notas']

        # La edición de flex_flag / estado_flexion la dejamos como está,
        # para no complicarte la plantilla. Siguen con los valores que venían del ESP32.

        file = request.files.get('espectrograma')
        if file and file.filename != '':
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            registro.espectrograma = filename

        db.session.commit()
        return redirect(url_for('detalle', id=registro.id))

    return render_template('agregar.html', editando=True, reg=registro)


@app.route('/eliminar/<int:id>')
def eliminar(id):
    registro = Medicion.query.get_or_404(id)
    db.session.delete(registro)
    db.session.commit()
    return redirect(url_for('historial'))


# --- RUTA PARA EL ESP32 (API) ---
@app.route('/api/recibir', methods=['POST'])
def recibir_datos_esp32():
    """
    Endpoint que recibe el JSON desde tu script de Python (el predictor).
    Aquí aprovechamos para guardar también el flex_flag y el texto de estado de flexión.
    """
    try:
        datos = request.get_json()

        if not datos:
            return jsonify({"error": "No se recibieron datos"}), 400

        # === 1. Leer predicciones por canal ===
        pred_L = datos.get('pred_L')
        pred_R = datos.get('pred_R')

        alerta_global = None

        if pred_L is not None and pred_R is not None:
            pred_L = int(pred_L)
            pred_R = int(pred_R)

            alerta_global = 1 if (pred_L == 1 or pred_R == 1) else 0
            clasificacion_final = "Alerta" if alerta_global == 1 else "No alerta"
        else:
            clasificacion_final = "No alerta"  # valor por defecto

        # === 2. Leer info de flexión (flex_flag + estado_flexion) ===
        flex_flag = datos.get('flex_flag', None)
        estado_flexion = datos.get('estado_flexion', None)

        # Normalizamos flex_flag a int o None
        if flex_flag is not None:
            try:
                flex_flag = int(flex_flag)
            except ValueError:
                flex_flag = None

        # Si no vino texto pero sí flag, generamos uno simple
        if estado_flexion is None:
            if flex_flag == 1:
                estado_flexion = "Toma válida (flexión en rango)"
            elif flex_flag == 0:
                estado_flexion = "Toma NO válida (flexión fuera de rango)"

        # === 3. Guardar en BD ===
        nuevo_registro = Medicion(
            paciente_id=datos.get('paciente_id', 'ESP32-Auto'),
            edad=datos.get('edad', 0),
            frecuencia=datos.get('frecuencia', 0.0),
            rms=datos.get('rms', 0.0),
            duracion=datos.get('duracion', 0.0),
            angulo=datos.get('angulo', 0.0),
            clasificacion=clasificacion_final,
            notas="Dato automático recibido desde ESP32",
            espectrograma="sensor_icon.png",
            flex_flag=flex_flag,
            estado_flexion=estado_flexion
        )

        db.session.add(nuevo_registro)
        db.session.commit()

        print(f"Recibido ESP32 | L={pred_L} R={pred_R} | ALARMA={clasificacion_final} | FLEX={flex_flag} {estado_flexion}")

        return jsonify({
            "mensaje": "Guardado exitosamente",
            "clasificacion": clasificacion_final,
            "alerta_global": alerta_global,
            "flex_flag": flex_flag,
            "estado_flexion": estado_flexion
        }), 201

    except Exception as e:
        print(f"Error ESP32: {e}")
        return jsonify({"error": str(e)}), 500


if __name__ == '__main__':
    app.run(debug=True)