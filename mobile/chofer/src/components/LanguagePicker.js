import React, { useState } from 'react';
import { Modal, View, Text, StyleSheet, TouchableOpacity, ScrollView, Alert } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import * as SecureStore from 'expo-secure-store';
import { useI18n, getDeviceLanguage, directionalIcon, LANGUAGE_KEY } from '../shared/i18n';

/**
 * Selector de idioma (12 idiomas + "idioma del telefono").
 * variant="light": enlace compacto blanco (pantalla de inicio de sesion).
 * variant="row": renglon de ajustes en Perfil (usa theme).
 */
export default function LanguagePicker({ variant = 'row', theme = {} }) {
  const { t, language, languages, languageNames, changeLanguage } = useI18n();
  const [open, setOpen] = useState(false);
  const [followsDevice, setFollowsDevice] = useState(null);

  const openPicker = async () => {
    try {
      setFollowsDevice(!(await SecureStore.getItemAsync(LANGUAGE_KEY)));
    } catch (error) {
      setFollowsDevice(null);
    }
    setOpen(true);
  };

  const choose = async (lang) => {
    setOpen(false);
    const { needsRestart } = await changeLanguage(lang);
    if (needsRestart) {
      // React Native solo cambia la direccion (arabe <-> el resto) al reabrir la app.
      Alert.alert(t('lang.restartTitle'), t('lang.restartBody'));
    }
  };

  const trigger =
    variant === 'light' ? (
      <TouchableOpacity style={styles.lightTrigger} onPress={openPicker} accessibilityRole="button">
        <Ionicons name="globe-outline" size={16} color="rgba(255,255,255,0.85)" />
        <Text style={styles.lightText}>{languageNames[language]}</Text>
      </TouchableOpacity>
    ) : (
      <TouchableOpacity style={styles.row} onPress={openPicker} accessibilityRole="button">
        <View style={styles.rowLeft}>
          <Ionicons name="language" size={20} color={theme.primary || '#6366f1'} />
          <Text style={[styles.rowLabel, { color: theme.text || '#111827' }]}>{t('lang.label')}</Text>
        </View>
        <View style={styles.rowRight}>
          <Text style={[styles.rowValue, { color: theme.textSecondary || '#6b7280' }]}>{languageNames[language]}</Text>
          <Ionicons name={directionalIcon('chevron-forward')} size={18} color={theme.textDisabled || '#9ca3af'} />
        </View>
      </TouchableOpacity>
    );

  return (
    <>
      {trigger}
      <Modal visible={open} transparent animationType="slide" onRequestClose={() => setOpen(false)}>
        <View style={styles.overlay}>
          <View style={[styles.sheet, { backgroundColor: theme.surface || '#ffffff' }]}>
            <Text style={[styles.sheetTitle, { color: theme.text || '#111827' }]}>{t('lang.choose')}</Text>
            <ScrollView>
              <Option
                label={t('lang.device', { name: languageNames[getDeviceLanguage()] })}
                selected={followsDevice === true}
                onPress={() => choose('device')}
                theme={theme}
              />
              {languages.map((lang) => (
                <Option
                  key={lang}
                  label={languageNames[lang]}
                  selected={followsDevice !== true && lang === language}
                  onPress={() => choose(lang)}
                  theme={theme}
                />
              ))}
            </ScrollView>
            <TouchableOpacity style={styles.closeBtn} onPress={() => setOpen(false)}>
              <Text style={[styles.closeText, { color: theme.primary || '#6366f1' }]}>{t('common.close')}</Text>
            </TouchableOpacity>
          </View>
        </View>
      </Modal>
    </>
  );
}

function Option({ label, selected, onPress, theme }) {
  return (
    <TouchableOpacity style={[styles.option, { borderBottomColor: theme.border || '#e5e7eb' }]} onPress={onPress}>
      <Text style={[styles.optionText, { color: theme.text || '#111827' }, selected && styles.optionSelected]}>{label}</Text>
      {selected && <Ionicons name="checkmark" size={20} color={theme.primary || '#6366f1'} />}
    </TouchableOpacity>
  );
}

const styles = StyleSheet.create({
  lightTrigger: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingVertical: 10,
  },
  lightText: { color: 'rgba(255,255,255,0.85)', fontSize: 14, fontWeight: '600' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: 14,
  },
  rowLeft: { flexDirection: 'row', alignItems: 'center', gap: 12 },
  rowRight: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  rowLabel: { fontSize: 15, fontWeight: '500' },
  rowValue: { fontSize: 14 },
  overlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.45)', justifyContent: 'flex-end' },
  sheet: { maxHeight: '80%', borderTopLeftRadius: 20, borderTopRightRadius: 20, padding: 20 },
  sheetTitle: { fontSize: 18, fontWeight: '700', marginBottom: 12 },
  option: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: 14,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  optionText: { fontSize: 16 },
  optionSelected: { fontWeight: '700' },
  closeBtn: { alignItems: 'center', paddingTop: 14 },
  closeText: { fontSize: 16, fontWeight: '600' },
});
