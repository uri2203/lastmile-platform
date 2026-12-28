import React, { useState, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  Modal,
  Alert,
  KeyboardAvoidingView,
  Platform,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useTheme } from '../theme-context';
import Input from '../shared/components/Input';
import Button from '../shared/components/Button';
import { get, post } from '../shared/api';
import { formatCurrency, getUnidades, kmEnUnidad } from '../shared/formatters';
import { validateRequired, validatePhone } from '../shared/validators';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import { useI18n, directionalIcon } from '../shared/i18n';
import { t as translate } from '../shared/i18n-core';
import { localizedError } from '../shared/errors';
import { parseLocaleNumber } from '../shared/numbers';

// Respaldo si no se pueden leer los metodos del tenant (nombres en payment.<CODE>).
const DEFAULT_PAYMENT_METHODS = [
  { code: 'EFECTIVO', name: '' },
  { code: 'TARJETA', name: '' },
];

/** Nombre de la forma de pago en el idioma activo (el servidor lo manda en espanol). */
export function paymentMethodName(method) {
  const code = String(method?.code || '').toUpperCase();
  const key = code === 'EFECTIVO' ? 'payment.cashOnDelivery' : `payment.${code}`;
  const text = translate(key);
  return text !== key ? text : method?.name || code;
}

/** Desglose del costo en el idioma activo. */
export function describeBreakdown(b) {
  if (!b) return '';
  const lines = [];
  if (b.zona) lines.push(translate('create.breakdown.zone', { zone: b.zona }));
  lines.push(translate('create.breakdown.base', { amount: formatCurrency(b.base || 0) }));
  if (b.cargo_peso) {
    lines.push(translate('create.breakdown.weight', { kg: b.peso_kg, amount: formatCurrency(b.cargo_peso) }));
  }
  if (typeof b.distancia_km === 'number') {
    const amount = formatCurrency(b.cargo_distancia || 0);
    // Empresas en millas (EE. UU., Reino Unido): la distancia se muestra en mi.
    lines.push(getUnidades() === 'mi'
      ? translate('create.breakdown.distance_mi', { mi: kmEnUnidad(b.distancia_km), amount })
      : translate('create.breakdown.distance', { km: b.distancia_km, amount }));
  }
  if (b.seguro) lines.push(translate('create.breakdown.insurance', { amount: formatCurrency(b.seguro) }));
  if (b.recargo_urgente) lines.push(translate('create.breakdown.urgent', { amount: formatCurrency(b.recargo_urgente) }));
  if (b.se_aplico_minimo) lines.push(translate('create.breakdown.minimum', { amount: formatCurrency(b.minimo || 0) }));
  lines.push(translate('create.breakdown.total', { amount: formatCurrency(b.total || 0) }));
  if (b.nota_codigo) {
    lines.push(`\n${translate(`create.breakdown.note.${b.nota_codigo}`)}`);
  } else if (b.nota) {
    lines.push(`\n${b.nota}`);
  }
  return lines.join('\n');
}

// Nombres en create.service.<id> (12 idiomas); el id es el que guarda el backend.
const SERVICE_TYPES = [
  {
    id: 'express',
    hours: '2-4',
    icon: 'flash',
    color: colors.error[500],
  },
  {
    id: 'estandar',
    hours: '24-48',
    icon: 'time',
    color: colors.primary[500],
  },
  {
    id: 'economico',
    hours: '48-72',
    icon: 'leaf',
    color: colors.success[500],
  },
];

export default function CreateShipmentScreen({ navigation }) {
  const { theme } = useTheme();
  const { t } = useI18n();
  const [loading, setLoading] = useState(false);
  const [showSummary, setShowSummary] = useState(false);

  // Origin
  const [originAddress, setOriginAddress] = useState('');
  const [originAddressError, setOriginAddressError] = useState('');

  // Destination
  const [destAddress, setDestAddress] = useState('');
  const [destContact, setDestContact] = useState('');
  const [destPhone, setDestPhone] = useState('');
  const [destAddressError, setDestAddressError] = useState('');
  const [destContactError, setDestContactError] = useState('');
  const [destPhoneError, setDestPhoneError] = useState('');

  // Package
  const [weight, setWeight] = useState('');
  const [description, setDescription] = useState('');
  const [declaredValue, setDeclaredValue] = useState('');
  const [weightError, setWeightError] = useState('');
  const [descriptionError, setDescriptionError] = useState('');

  // Service
  const [serviceType, setServiceType] = useState('estandar');

  // Payment (metodos habilitados del tenant)
  const [paymentMethods, setPaymentMethods] = useState(DEFAULT_PAYMENT_METHODS);
  const [paymentMethod, setPaymentMethod] = useState('EFECTIVO');

  useEffect(() => {
    let cancelled = false;
    get('/api/mobile/payment-methods')
      .then((res) => {
        const list = Array.isArray(res?.methods) ? res.methods : Array.isArray(res?.data) ? res.data : [];
        const normalized = list
          .map((m) => ({ code: String(m.code || m.id || '').toUpperCase(), name: m.name || m.metodo || m.code }))
          .filter((m) => m.code);
        if (!cancelled && normalized.length) {
          setPaymentMethods(normalized);
          if (!normalized.some((m) => m.code === 'EFECTIVO')) {
            setPaymentMethod(normalized[0].code);
          }
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  const selectedPayment = paymentMethods.find((m) => m.code === paymentMethod);

  const selectedService = SERVICE_TYPES.find((s) => s.id === serviceType);

  const validateForm = () => {
    let valid = true;

    const addr1 = validateRequired(originAddress, t('create.pickupAddress'));
    if (!addr1.valid) { setOriginAddressError(addr1.error); valid = false; } else { setOriginAddressError(''); }

    const addr2 = validateRequired(destAddress, t('create.deliveryAddress'));
    if (!addr2.valid) { setDestAddressError(addr2.error); valid = false; } else { setDestAddressError(''); }

    const cnt2 = validateRequired(destContact, t('create.contactName'));
    if (!cnt2.valid) { setDestContactError(cnt2.error); valid = false; } else { setDestContactError(''); }

    const ph2 = validatePhone(destPhone);
    if (!ph2.valid) { setDestPhoneError(ph2.error); valid = false; } else { setDestPhoneError(''); }

    const wgt = validateRequired(weight, t('create.weightField'));
    const weightValue = parseLocaleNumber(weight, { maxDecimals: 3 });
    if (!wgt.valid) { setWeightError(wgt.error); valid = false; }
    else if (!(weightValue > 0)) { setWeightError(t('create.invalidNumber')); valid = false; }
    else { setWeightError(''); }

    const desc = validateRequired(description, t('create.descriptionField'));
    if (!desc.valid) { setDescriptionError(desc.error); valid = false; } else { setDescriptionError(''); }

    return valid;
  };

  const handleCreate = () => {
    if (!validateForm()) return;
    setShowSummary(true);
  };

  const confirmCreate = async () => {
    setShowSummary(false);
    setLoading(true);
    try {
      const payload = {
        origin_address: originAddress,
        destination_address: destAddress,
        destination_contact: destContact,
        destination_phone: destPhone,
        // Acepta "2,5" / "1.234,50" / digitos arabes o devanagari (antes parseFloat).
        weight_kg: parseLocaleNumber(weight, { maxDecimals: 3 }) || 0,
        description,
        declared_value: parseLocaleNumber(declaredValue, { maxDecimals: 2 }) || 0,
        service_type: serviceType,
        payment_method: paymentMethod,
      };
      const response = await post('/api/shipments', payload);
      const created = response?.shipment || response?.data || response || {};
      const shipmentId = created.id ?? created.ped_id ?? created.shipmentId ?? created.PED_ID ?? null;
      const breakdown = describeBreakdown(response?.cost_breakdown);

      Alert.alert(t('create.createdTitle'), `${t('create.created')}${breakdown ? `\n\n${breakdown}` : ''}`, [
        {
          text: t('create.viewShipment'),
          onPress: () => {
            if (shipmentId !== null) {
              navigation.navigate('Rastrear', {
                screen: 'ShipmentDetail',
                params: { shipmentId },
              });
            } else {
              navigation.navigate('Rastrear', { screen: 'TrackingList' });
            }
          },
        },
      ]);
    } catch (error) {
      Alert.alert(t('common.error'), localizedError(error, 'create.error'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <KeyboardAvoidingView
      style={[styles.container, { backgroundColor: theme.background }]}
      behavior={Platform.OS === 'ios' ? 'padding' : undefined}
    >
      <ScrollView contentContainerStyle={styles.scrollContent} showsVerticalScrollIndicator={false}>
        {/* Header */}
        <View style={styles.header}>
          <TouchableOpacity onPress={() => navigation.goBack()} style={styles.backButton}>
            <Ionicons name={directionalIcon('arrow-back')} size={24} color={theme.text} />
          </TouchableOpacity>
          <Text style={[styles.headerTitle, { color: theme.text }]}>{t('dashboard.newShipment')}</Text>
          <View style={{ width: 40 }} />
        </View>

        {/* Origin Section */}
        <View style={styles.section}>
          <View style={styles.sectionHeader}>
            <Ionicons name="location" size={20} color={colors.primary[500]} />
            <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('create.originSection')}</Text>
          </View>
          <Input
            label={t('create.pickupAddress')}
            value={originAddress}
            onChangeText={(v) => { setOriginAddress(v); if (originAddressError) setOriginAddressError(''); }}
            placeholder={t('create.addressPlaceholder')}
            error={originAddressError}
            icon={<Ionicons name="location-outline" size={20} color={colors.neutral[400]} />}
            required
          />
        </View>

        {/* Destination Section */}
        <View style={styles.section}>
          <View style={styles.sectionHeader}>
            <Ionicons name="flag" size={20} color={colors.success[500]} />
            <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('create.destinationSection')}</Text>
          </View>
          <Input
            label={t('create.deliveryAddress')}
            value={destAddress}
            onChangeText={(v) => { setDestAddress(v); if (destAddressError) setDestAddressError(''); }}
            placeholder={t('create.addressPlaceholder')}
            error={destAddressError}
            icon={<Ionicons name="location-outline" size={20} color={colors.neutral[400]} />}
            required
          />
          <Input
            label={t('create.contactName')}
            value={destContact}
            onChangeText={(v) => { setDestContact(v); if (destContactError) setDestContactError(''); }}
            placeholder={t('create.contactPlaceholder')}
            error={destContactError}
            icon={<Ionicons name="person-outline" size={20} color={colors.neutral[400]} />}
            required
          />
          <Input
            label={t('create.contactPhone')}
            value={destPhone}
            onChangeText={(v) => { setDestPhone(v); if (destPhoneError) setDestPhoneError(''); }}
            placeholder={t('create.phonePlaceholder')}
            error={destPhoneError}
            keyboardType="phone-pad"
            icon={<Ionicons name="call-outline" size={20} color={colors.neutral[400]} />}
            required
          />
        </View>

        {/* Package Details */}
        <View style={styles.section}>
          <View style={styles.sectionHeader}>
            <Ionicons name="cube" size={20} color={colors.accent[500]} />
            <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('create.packageSection')}</Text>
          </View>
          <Input
            label={t('create.weight')}
            value={weight}
            onChangeText={(v) => { setWeight(v); if (weightError) setWeightError(''); }}
            placeholder="0.0"
            error={weightError}
            keyboardType="decimal-pad"
            icon={<Ionicons name="scale-outline" size={20} color={colors.neutral[400]} />}
            required
          />
          <Input
            label={t('create.description')}
            value={description}
            onChangeText={(v) => { setDescription(v); if (descriptionError) setDescriptionError(''); }}
            placeholder={t('create.descriptionPlaceholder')}
            error={descriptionError}
            icon={<Ionicons name="document-text-outline" size={20} color={colors.neutral[400]} />}
            required
          />
          <Input
            label={t('create.declaredValue')}
            value={declaredValue}
            onChangeText={setDeclaredValue}
            placeholder="$0.00"
            keyboardType="decimal-pad"
            icon={<Ionicons name="cash-outline" size={20} color={colors.neutral[400]} />}
          />
        </View>

        {/* Service Type */}
        <View style={styles.section}>
          <View style={styles.sectionHeader}>
            <Ionicons name="rocket" size={20} color="#7c3aed" />
            <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('create.serviceSection')}</Text>
          </View>
          <View style={styles.serviceOptions}>
            {SERVICE_TYPES.map((service) => (
              <TouchableOpacity
                key={service.id}
                style={[
                  styles.serviceOption,
                  {
                    backgroundColor: serviceType === service.id ? service.color + '15' : theme.surface,
                    borderColor: serviceType === service.id ? service.color : theme.border,
                  },
                ]}
                onPress={() => setServiceType(service.id)}
                activeOpacity={0.7}
              >
                <Ionicons
                  name={service.icon}
                  size={24}
                  color={serviceType === service.id ? service.color : theme.textSecondary}
                />
                <Text
                  style={[
                    styles.serviceName,
                    {
                      color: serviceType === service.id ? service.color : theme.text,
                      fontWeight: serviceType === service.id ? '700' : '500',
                    },
                  ]}
                >
                  {t(`create.service.${service.id}`)}
                </Text>
                <Text style={[styles.serviceTime, { color: theme.textSecondary }]}>
                  {t('create.serviceHours', { range: service.hours })}
                </Text>
              </TouchableOpacity>
            ))}
          </View>
        </View>

        {/* Payment Method */}
        <View style={styles.section}>
          <View style={styles.sectionHeader}>
            <Ionicons name="card" size={20} color={colors.success[600]} />
            <Text style={[styles.sectionTitle, { color: theme.text }]}>{t('create.paymentSection')}</Text>
          </View>
          <View style={styles.paymentOptions}>
            {paymentMethods.map((m) => {
              const active = m.code === paymentMethod;
              return (
                <TouchableOpacity
                  key={m.code}
                  style={[
                    styles.paymentOption,
                    {
                      backgroundColor: active ? colors.primary[500] + '15' : theme.surface,
                      borderColor: active ? colors.primary[500] : theme.border,
                    },
                  ]}
                  onPress={() => setPaymentMethod(m.code)}
                  activeOpacity={0.7}
                >
                  <Ionicons
                    name={active ? 'radio-button-on' : 'radio-button-off'}
                    size={18}
                    color={active ? colors.primary[500] : theme.textSecondary}
                  />
                  <Text style={[styles.paymentName, { color: theme.text, fontWeight: active ? '700' : '500' }]}>
                    {paymentMethodName(m)}
                  </Text>
                </TouchableOpacity>
              );
            })}
          </View>
        </View>

        {/* Cost Note */}
        <View style={[styles.costNoteCard, { backgroundColor: theme.surface }]}>
          <Ionicons name="information-circle-outline" size={18} color={theme.textSecondary} />
          <Text style={[styles.costNoteText, { color: theme.textSecondary }]}>
            {t('create.costNote')}
          </Text>
        </View>

        {/* Create Button */}
        <Button
          title={t('create.submit')}
          onPress={handleCreate}
          loading={loading}
          disabled={loading}
          size="lg"
          style={styles.createButton}
        />

        <View style={{ height: 40 }} />
      </ScrollView>

      {/* Summary Modal */}
      <Modal visible={showSummary} transparent animationType="slide">
        <View style={styles.modalOverlay}>
          <View style={[styles.modalContent, { backgroundColor: theme.surface }]}>
            <Text style={[styles.modalTitle, { color: theme.text }]}>{t('create.summaryTitle')}</Text>

            <View style={styles.summarySection}>
              <Text style={[styles.summaryLabel, { color: theme.textSecondary }]}>{t('shipment.origin')}</Text>
              <Text style={[styles.summaryValue, { color: theme.text }]}>{originAddress}</Text>
            </View>

            <View style={styles.summaryDivider} />

            <View style={styles.summarySection}>
              <Text style={[styles.summaryLabel, { color: theme.textSecondary }]}>{t('shipment.destination')}</Text>
              <Text style={[styles.summaryValue, { color: theme.text }]}>{destAddress}</Text>
              <Text style={[styles.summaryContact, { color: theme.textSecondary }]}>
                {destContact} · {destPhone}
              </Text>
            </View>

            <View style={styles.summaryDivider} />

            <View style={styles.summaryRow}>
              <Text style={[styles.summaryLabel, { color: theme.textSecondary }]}>{t('create.service')}</Text>
              <Text style={[styles.summaryValue, { color: theme.text }]}>{selectedService ? t(`create.service.${selectedService.id}`) : ''}</Text>
            </View>
            <View style={styles.summaryRow}>
              <Text style={[styles.summaryLabel, { color: theme.textSecondary }]}>{t('detail.payment')}</Text>
              <Text style={[styles.summaryValue, { color: theme.text }]}>{selectedPayment ? paymentMethodName(selectedPayment) : paymentMethod}</Text>
            </View>
            <View style={styles.summaryRow}>
              <Text style={[styles.summaryLabel, { color: theme.textSecondary }]}>{t('create.weightField')}</Text>
              <Text style={[styles.summaryValue, { color: theme.text }]}>{t('create.weightValue', { kg: weight })}</Text>
            </View>
            <Text style={[styles.summaryContact, { color: theme.textSecondary }]}>
              {t('create.finalCostNote')}
            </Text>

            <View style={styles.modalActions}>
              <Button
                title={t('common.cancel')}
                onPress={() => setShowSummary(false)}
                variant="secondary"
                style={styles.modalButton}
              />
              <Button
                title={t('common.confirm')}
                onPress={confirmCreate}
                loading={loading}
                style={styles.modalButton}
              />
            </View>
          </View>
        </View>
      </Modal>
    </KeyboardAvoidingView>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
  scrollContent: {
    paddingHorizontal: spacing[4],
    paddingTop: spacing[10],
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: spacing[6],
  },
  backButton: {
    width: 40,
    height: 40,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  headerTitle: {
    fontSize: typography.fontSize.xl,
    fontWeight: '700',
  },
  section: {
    marginBottom: spacing[6],
  },
  sectionHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    marginBottom: spacing[3],
  },
  sectionTitle: {
    fontSize: typography.fontSize.lg,
    fontWeight: '700',
  },
  paymentOptions: {
    gap: spacing[2],
  },
  paymentOption: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    borderWidth: 1.5,
    borderRadius: borderRadius.lg,
    paddingVertical: spacing[3],
    paddingHorizontal: spacing[4],
  },
  paymentName: {
    fontSize: typography.fontSize.base,
  },
  serviceOptions: {
    flexDirection: 'row',
    gap: spacing[3],
  },
  serviceOption: {
    flex: 1,
    alignItems: 'center',
    paddingVertical: spacing[4],
    paddingHorizontal: spacing[2],
    borderRadius: borderRadius.lg,
    borderWidth: 2,
  },
  serviceName: {
    fontSize: typography.fontSize.sm,
    marginTop: spacing[2],
    marginBottom: 2,
  },
  serviceTime: {
    fontSize: typography.fontSize.xs,
  },
  costNoteCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[2],
    padding: spacing[4],
    borderRadius: borderRadius.lg,
    marginBottom: spacing[6],
  },
  costNoteText: {
    fontSize: typography.fontSize.sm,
    flex: 1,
  },
  createButton: {
    width: '100%',
  },
  modalOverlay: {
    flex: 1,
    backgroundColor: 'rgba(0,0,0,0.5)',
    justifyContent: 'flex-end',
  },
  modalContent: {
    borderTopLeftRadius: borderRadius.xl,
    borderTopRightRadius: borderRadius.xl,
    padding: spacing[6],
    maxHeight: '80%',
  },
  modalTitle: {
    fontSize: typography.fontSize.xl,
    fontWeight: '700',
    textAlign: 'center',
    marginBottom: spacing[5],
  },
  summarySection: {
    marginBottom: spacing[3],
  },
  summaryLabel: {
    fontSize: typography.fontSize.xs,
    fontWeight: '500',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
    marginBottom: 4,
  },
  summaryValue: {
    fontSize: typography.fontSize.base,
    fontWeight: '600',
  },
  summaryContact: {
    fontSize: typography.fontSize.sm,
    marginTop: 2,
  },
  summaryDivider: {
    height: 1,
    backgroundColor: colors.neutral[200],
    marginVertical: spacing[3],
  },
  summaryRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: spacing[2],
  },
  modalActions: {
    flexDirection: 'row',
    gap: spacing[3],
    marginTop: spacing[5],
  },
  modalButton: {
    flex: 1,
  },
});
