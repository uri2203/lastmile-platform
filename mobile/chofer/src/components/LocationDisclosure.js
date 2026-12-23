import React from 'react';
import { Modal, View, Text, StyleSheet, ScrollView, TouchableOpacity, Linking } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { API_URL } from '../shared/config';

/**
 * Divulgacion destacada de ubicacion en segundo plano (requisito de Google
 * Play). Se muestra ANTES del dialogo de permisos del sistema y explica en
 * lenguaje claro que se recopila, cuando, para que y con quien se comparte.
 */
export default function LocationDisclosure({ visible, onAccept, onDecline }) {
  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onDecline}>
      <View style={styles.container}>
        <ScrollView contentContainerStyle={styles.content}>
          <View style={styles.iconWrap}>
            <Ionicons name="location" size={40} color="#6366f1" />
          </View>
          <Text style={styles.title}>Uso de tu ubicación</Text>
          <Text style={styles.lead}>
            Last Mile Chofer recopila tu ubicación, incluso cuando la app está cerrada o no la estás usando,
            para rastrear en tiempo real las entregas que tienes asignadas.
          </Text>

          <Text style={styles.subtitle}>Qué hacemos con ella</Text>
          <Bullet text="Mostrar a tu empresa y al cliente dónde va su envío mientras estás en ruta." />
          <Bullet text="Calcular tiempos estimados de llegada y optimizar tus rutas." />
          <Bullet text="Guardar el recorrido de cada entrega como respaldo ante aclaraciones." />

          <Text style={styles.subtitle}>Cuándo se recopila</Text>
          <Bullet text="Solo mientras tienes la sesión iniciada y el rastreo GPS activado. Verás una notificación fija mientras esté activo." />
          <Bullet text="Puedes apagarlo en Perfil > Rastreo GPS o cerrando sesión." />

          <Text style={styles.subtitle}>Con quién se comparte</Text>
          <Bullet text="Con la empresa de logística para la que trabajas y con el destinatario del pedido en curso. No la vendemos ni la usamos para publicidad." />

          <TouchableOpacity onPress={() => Linking.openURL(`${API_URL}/legal/aviso-privacidad.html`)}>
            <Text style={styles.link}>Leer el Aviso de Privacidad</Text>
          </TouchableOpacity>
        </ScrollView>

        <View style={styles.actions}>
          <TouchableOpacity style={[styles.btn, styles.btnGhost]} onPress={onDecline}>
            <Text style={[styles.btnText, styles.btnGhostText]}>Ahora no</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.btn, styles.btnPrimary]} onPress={onAccept}>
            <Text style={[styles.btnText, styles.btnPrimaryText]}>Aceptar y continuar</Text>
          </TouchableOpacity>
        </View>
      </View>
    </Modal>
  );
}

function Bullet({ text }) {
  return (
    <View style={styles.bullet}>
      <Ionicons name="checkmark-circle" size={18} color="#22c55e" style={styles.bulletIcon} />
      <Text style={styles.bulletText}>{text}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, backgroundColor: '#ffffff' },
  content: { padding: 24, paddingTop: 56 },
  iconWrap: {
    width: 72, height: 72, borderRadius: 36, backgroundColor: '#eef2ff',
    alignItems: 'center', justifyContent: 'center', alignSelf: 'center', marginBottom: 16,
  },
  title: { fontSize: 24, fontWeight: '700', color: '#111827', textAlign: 'center', marginBottom: 12 },
  lead: { fontSize: 16, color: '#111827', lineHeight: 23, marginBottom: 8 },
  subtitle: { fontSize: 16, fontWeight: '700', color: '#111827', marginTop: 18, marginBottom: 8 },
  bullet: { flexDirection: 'row', alignItems: 'flex-start', marginBottom: 8 },
  bulletIcon: { marginTop: 2, marginRight: 8 },
  bulletText: { flex: 1, fontSize: 15, color: '#374151', lineHeight: 21 },
  link: { color: '#4f46e5', fontWeight: '600', marginTop: 20, textDecorationLine: 'underline' },
  actions: { flexDirection: 'row', padding: 16, paddingBottom: 32, borderTopWidth: 1, borderTopColor: '#e5e7eb' },
  btn: { flex: 1, paddingVertical: 14, borderRadius: 10, alignItems: 'center', marginHorizontal: 6 },
  btnPrimary: { backgroundColor: '#6366f1' },
  btnGhost: { backgroundColor: '#f3f4f6' },
  btnText: { fontSize: 16, fontWeight: '600' },
  btnPrimaryText: { color: '#ffffff' },
  btnGhostText: { color: '#374151' },
});
