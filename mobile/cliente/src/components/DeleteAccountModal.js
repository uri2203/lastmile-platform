import React, { useState } from 'react';
import {
  Modal,
  View,
  Text,
  TextInput,
  StyleSheet,
  TouchableOpacity,
  ActivityIndicator,
  Linking,
  Alert,
} from 'react-native';
import { post } from '../shared/api';
import { getRefreshToken } from '../shared/auth';
import { API_BASE_URL } from '../shared/constants';

/**
 * Eliminacion de cuenta dentro de la app (requisito de Google Play).
 * Pide la contrasena y llama POST /api/mobile/account (confirm: true).
 */
export default function DeleteAccountModal({ visible, onClose, onDeleted, theme }) {
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const t = theme || {};

  const close = () => {
    if (loading) return;
    setPassword('');
    setError('');
    onClose && onClose();
  };

  const submit = async () => {
    if (!password) {
      setError('Escribe tu contraseña para confirmar.');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const refreshToken = await getRefreshToken().catch(() => null);
      const res = await post('/api/mobile/account', {
        password,
        confirm: true,
        refresh_token: refreshToken || '',
      });
      setPassword('');
      Alert.alert('Cuenta eliminada', res?.message || 'Tu cuenta fue eliminada.');
      onDeleted && onDeleted();
    } catch (e) {
      setError(e?.message || 'No se pudo eliminar la cuenta.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal visible={visible} transparent animationType="slide" onRequestClose={close}>
      <View style={styles.overlay}>
        <View style={[styles.card, { backgroundColor: t.surface || '#ffffff' }]}>
          <Text style={[styles.title, { color: t.text || '#111827' }]}>Eliminar mi cuenta</Text>
          <Text style={[styles.body, { color: t.textSecondary || '#4b5563' }]}>
            Se borran o anonimizan tu nombre, correo, teléfono, contraseña y dispositivos. Las facturas y los
            importes de los envíos se conservan sin vínculo contigo porque la ley fiscal obliga a guardarlos.
            Esta acción no se puede deshacer.
          </Text>
          <TouchableOpacity onPress={() => Linking.openURL(`${API_BASE_URL}/eliminar-cuenta.html`)}>
            <Text style={styles.link}>Ver detalles</Text>
          </TouchableOpacity>
          <TextInput
            style={[styles.input, { color: t.text || '#111827', borderColor: t.border || '#d1d5db' }]}
            placeholder="Tu contraseña"
            placeholderTextColor={t.textDisabled || '#9ca3af'}
            secureTextEntry
            autoCapitalize="none"
            value={password}
            onChangeText={setPassword}
            editable={!loading}
          />
          {!!error && <Text style={styles.error}>{error}</Text>}
          <View style={styles.actions}>
            <TouchableOpacity style={[styles.btn, styles.btnGhost]} onPress={close} disabled={loading}>
              <Text style={styles.btnGhostText}>Cancelar</Text>
            </TouchableOpacity>
            <TouchableOpacity style={[styles.btn, styles.btnDanger]} onPress={submit} disabled={loading}>
              {loading ? <ActivityIndicator color="#ffffff" /> : <Text style={styles.btnDangerText}>Eliminar</Text>}
            </TouchableOpacity>
          </View>
        </View>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  overlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.5)', justifyContent: 'flex-end' },
  card: { borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 24, paddingBottom: 40 },
  title: { fontSize: 20, fontWeight: '700', marginBottom: 8 },
  body: { fontSize: 14, lineHeight: 20, marginBottom: 8 },
  link: { color: '#4f46e5', fontWeight: '600', marginBottom: 16, textDecorationLine: 'underline' },
  input: { borderWidth: 1.5, borderRadius: 10, padding: 12, fontSize: 16, marginBottom: 8 },
  error: { color: '#dc2626', marginBottom: 8 },
  actions: { flexDirection: 'row', marginTop: 8 },
  btn: { flex: 1, paddingVertical: 14, borderRadius: 10, alignItems: 'center', marginHorizontal: 6 },
  btnGhost: { backgroundColor: '#f3f4f6' },
  btnGhostText: { color: '#374151', fontWeight: '600', fontSize: 16 },
  btnDanger: { backgroundColor: '#dc2626' },
  btnDangerText: { color: '#ffffff', fontWeight: '700', fontSize: 16 },
});
