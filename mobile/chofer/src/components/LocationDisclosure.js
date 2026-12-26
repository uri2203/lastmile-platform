import React from 'react';
import { Modal, View, Text, StyleSheet, ScrollView, TouchableOpacity, Linking } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { API_URL } from '../shared/config';
import { useI18n } from '../shared/i18n';

/**
 * Divulgacion destacada de ubicacion en segundo plano (requisito de Google
 * Play). Se muestra ANTES del dialogo de permisos del sistema y explica en
 * lenguaje claro que se recopila, cuando, para que y con quien se comparte.
 */
export default function LocationDisclosure({ visible, onAccept, onDecline }) {
  const { t } = useI18n();
  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onDecline}>
      <View style={styles.container}>
        <ScrollView contentContainerStyle={styles.content}>
          <View style={styles.iconWrap}>
            <Ionicons name="location" size={40} color="#6366f1" />
          </View>
          <Text style={styles.title}>{t('disclosure.title')}</Text>
          <Text style={styles.lead}>{t('disclosure.lead')}</Text>

          <Text style={styles.subtitle}>{t('disclosure.whatTitle')}</Text>
          <Bullet text={t('disclosure.what1')} />
          <Bullet text={t('disclosure.what2')} />
          <Bullet text={t('disclosure.what3')} />

          <Text style={styles.subtitle}>{t('disclosure.whenTitle')}</Text>
          <Bullet text={t('disclosure.when1')} />
          <Bullet text={t('disclosure.when2')} />

          <Text style={styles.subtitle}>{t('disclosure.shareTitle')}</Text>
          <Bullet text={t('disclosure.share1')} />

          <TouchableOpacity onPress={() => Linking.openURL(`${API_URL}/legal/aviso-privacidad.html`)}>
            <Text style={styles.link}>{t('disclosure.readPrivacy')}</Text>
          </TouchableOpacity>
        </ScrollView>

        <View style={styles.actions}>
          <TouchableOpacity style={[styles.btn, styles.btnGhost]} onPress={onDecline}>
            <Text style={[styles.btnText, styles.btnGhostText]}>{t('disclosure.decline')}</Text>
          </TouchableOpacity>
          <TouchableOpacity style={[styles.btn, styles.btnPrimary]} onPress={onAccept}>
            <Text style={[styles.btnText, styles.btnPrimaryText]}>{t('disclosure.accept')}</Text>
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
