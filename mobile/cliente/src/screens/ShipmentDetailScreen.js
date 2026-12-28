import React, { useState, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  Linking,
  Share,
  Alert,
  ActivityIndicator,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useTheme } from '../theme-context';
import Card from '../shared/components/Card';
import Badge from '../shared/components/Badge';
import Button from '../shared/components/Button';
import { get, del } from '../shared/api';
import { formatCurrency, formatDateTime, formatPhone } from '../shared/formatters';
import { API_BASE_URL } from '../shared/constants';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import { useI18n, directionalIcon } from '../shared/i18n';
import { localizedError } from '../shared/errors';

const MAP_HEIGHT = 220;

// Etiquetas en shipment.step.<step> (12 idiomas).
const TIMELINE_STEPS = [
  { key: 'PENDIENTE', step: 'created', icon: 'document-text' },
  { key: 'ASIGNADO', step: 'pickedUp', icon: 'cube' },
  { key: 'EN_RUTA', step: 'inTransit', icon: 'car' },
  { key: 'EN_RUTA', step: 'outForDelivery', icon: 'bicycle' },
  { key: 'ENTREGADO', step: 'delivered', icon: 'checkmark-circle' },
];

function getStepIndex(status) {
  const map = { PENDIENTE: 0, ASIGNADO: 1, RECOLECTADO: 1, EN_RUTA: 2, ENTREGADO: 4, CANCELADO: -1, FALLIDO: -1, NO_ENTREGADO: -1, DEVUELTO: -1 };
  return map[status] ?? 0;
}

/** Tipo de servicio traducido (express/estandar/economico); otro valor, tal cual. */
function serviceLabel(service, t) {
  const id = String(service || '').trim().toLowerCase();
  const key = `create.service.${id}`;
  const text = t(key);
  return text === key ? id.charAt(0).toUpperCase() + id.slice(1) : text;
}

export default function ShipmentDetailScreen({ route, navigation }) {
  const { theme } = useTheme();
  const { t } = useI18n();
  const { shipmentId } = route.params || {};
  const [shipment, setShipment] = useState(null);
  const [loading, setLoading] = useState(true);
  const [cancelling, setCancelling] = useState(false);

  useEffect(() => {
    fetchShipment();
  }, [shipmentId]);

  const fetchShipment = async () => {
    try {
      setLoading(true);
      const data = await get(`/api/shipments/${shipmentId}`);
      setShipment(data);
    } catch (error) {
      Alert.alert(t('common.error'), localizedError(error, 'shipment.loadError'));
      navigation.goBack();
    } finally {
      setLoading(false);
    }
  };

  const handleCallDriver = () => {
    if (shipment?.driver_phone) {
      Linking.openURL(`tel:${shipment.driver_phone}`);
    } else {
      Alert.alert(t('shipment.noDriverTitle'), t('shipment.noDriver'));
    }
  };

  const handleCancel = () => {
    Alert.alert(
      t('shipment.cancel'),
      t('shipment.cancelConfirm'),
      [
        { text: t('common.no'), style: 'cancel' },
        {
          text: t('shipment.cancelYes'),
          style: 'destructive',
          onPress: async () => {
            setCancelling(true);
            try {
              await del(`/api/shipments/${shipmentId}`);
              Alert.alert(t('shipment.cancelledTitle'), t('shipment.cancelled'), [
                { text: t('common.ok'), onPress: () => navigation.goBack() },
              ]);
            } catch (error) {
              Alert.alert(t('common.error'), localizedError(error, 'shipment.cancelError'));
            } finally {
              setCancelling(false);
            }
          },
        },
      ]
    );
  };

  const handleShareTracking = async () => {
    const tracking = shipment?.tracking_number || shipment?.folio || shipmentId;
    const url = `${API_BASE_URL}/tracking-cliente.html?pedido=${encodeURIComponent(tracking)}`;
    const message = t('shipment.shareMessage', { tracking, url });
    // Hoja de compartir del sistema (WhatsApp, SMS, correo...); antes solo
    // se mostraba un aviso con el enlace.
    try {
      await Share.share({ title: t('shipment.shareTitle'), message });
    } catch (error) {
      Alert.alert(t('shipment.shareTitle'), message, [{ text: t('common.close') }]);
    }
  };

  if (loading) {
    return (
      <View style={[styles.loadingContainer, { backgroundColor: theme.background }]}>
        <ActivityIndicator size="large" color={theme.primary} />
      </View>
    );
  }

  if (!shipment) return null;

  const currentStep = getStepIndex(shipment.status);
  const origin = shipment.origin_address || shipment.origen || '—';
  const destination = shipment.destination_address || shipment.destino || '—';

  return (
    <View style={[styles.container, { backgroundColor: theme.background }]}>
      <ScrollView showsVerticalScrollIndicator={false}>
        {/* Map placeholder */}
        <View style={[styles.mapContainer, { backgroundColor: theme.surfaceVariant }]}>
          <View style={styles.mapPlaceholder}>
            <Ionicons name="cube" size={48} color={theme.primary} />
            <Text style={[styles.mapPlaceholderText, { color: theme.textSecondary }]}>
              {destination}
            </Text>
            <TouchableOpacity
              style={[styles.openMapsBtn, { backgroundColor: theme.primary }]}
              onPress={() => {
                const url = `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(destination)}`;
                Linking.openURL(url);
              }}
            >
              <Ionicons name="open-outline" size={16} color="#fff" />
              <Text style={styles.openMapsText}>{t('detail.openMaps')}</Text>
            </TouchableOpacity>
          </View>

          {/* Back button overlay */}
          <TouchableOpacity
            style={styles.backOverlay}
            onPress={() => navigation.goBack()}
          >
            <Ionicons name={directionalIcon('arrow-back')} size={24} color={theme.text} />
          </TouchableOpacity>
        </View>

        <View style={styles.content}>
          {/* Status Card */}
          <Card style={[styles.statusCard, { backgroundColor: theme.surface }]}>
            <View style={styles.statusHeader}>
              <View>
                <Text style={[styles.trackingLabel, { color: theme.textSecondary }]}>{t('shipment.tracking')}</Text>
                <Text style={[styles.trackingNumber, { color: theme.text }]}>
                  {shipment.tracking_number || shipment.folio || '—'}
                </Text>
              </View>
              <Badge status={shipment.status || 'PENDIENTE'} />
            </View>

            <View style={styles.routeContainer}>
              <View style={styles.routePoint}>
                <View style={[styles.routeDot, { backgroundColor: colors.primary[500] }]} />
                <View style={styles.routeTextContainer}>
                  <Text style={[styles.routeLabel, { color: theme.textSecondary }]}>{t('shipment.origin')}</Text>
                  <Text style={[styles.routeAddress, { color: theme.text }]} numberOfLines={2}>
                    {origin}
                  </Text>
                </View>
              </View>
              <View style={styles.routeLineContainer}>
                <View style={[styles.routeLine, { backgroundColor: theme.border }]} />
                <Ionicons name="airplane" size={16} color={theme.primary} />
                <View style={[styles.routeLine, { backgroundColor: theme.border }]} />
              </View>
              <View style={styles.routePoint}>
                <View style={[styles.routeDot, { backgroundColor: colors.success[500] }]} />
                <View style={styles.routeTextContainer}>
                  <Text style={[styles.routeLabel, { color: theme.textSecondary }]}>{t('shipment.destination')}</Text>
                  <Text style={[styles.routeAddress, { color: theme.text }]} numberOfLines={2}>
                    {destination}
                  </Text>
                </View>
              </View>
            </View>
          </Card>

          {/* Timeline */}
          <Card style={[styles.timelineCard, { backgroundColor: theme.surface }]}>
            <Text style={[styles.cardTitle, { color: theme.text }]}>{t('shipment.progress')}</Text>
            {TIMELINE_STEPS.map((step, index) => {
              const isCompleted = index <= currentStep;
              const isCurrent = index === currentStep;
              const isLast = index === TIMELINE_STEPS.length - 1;

              return (
                <View key={index} style={styles.timelineStep}>
                  <View style={styles.timelineLeft}>
                    <View
                      style={[
                        styles.timelineIcon,
                        {
                          backgroundColor: isCompleted ? colors.primary[500] : colors.neutral[200],
                          borderColor: isCurrent ? colors.primary[300] : 'transparent',
                        },
                      ]}
                    >
                      {isCompleted ? (
                        <Ionicons
                          name={step.icon}
                          size={16}
                          color="#fff"
                        />
                      ) : (
                        <View style={styles.timelineEmptyDot} />
                      )}
                    </View>
                    {!isLast && (
                      <View
                        style={[
                          styles.timelineConnector,
                          {
                            backgroundColor:
                              index < currentStep ? colors.primary[500] : colors.neutral[200],
                          },
                        ]}
                      />
                    )}
                  </View>
                  <View style={styles.timelineContent}>
                    <Text
                      style={[
                        styles.timelineLabel,
                        {
                          color: isCompleted ? theme.text : theme.textDisabled,
                          fontWeight: isCurrent ? '700' : '500',
                        },
                      ]}
                    >
                      {t(`shipment.step.${step.step}`)}
                    </Text>
                    {isCurrent && (
                      <Text style={[styles.timelineCurrent, { color: theme.primary }]}>{t('shipment.currentStatus')}</Text>
                    )}
                  </View>
                </View>
              );
            })}
          </Card>

          {/* Driver Info */}
          {shipment.driver_name && (
            <Card style={[styles.driverCard, { backgroundColor: theme.surface }]}>
              <Text style={[styles.cardTitle, { color: theme.text }]}>{t('shipment.yourDriver')}</Text>
              <View style={styles.driverInfo}>
                <View style={[styles.driverAvatar, { backgroundColor: colors.primary[100] }]}>
                  <Ionicons name="person" size={24} color={colors.primary[500]} />
                </View>
                <View style={styles.driverDetails}>
                  <Text style={[styles.driverName, { color: theme.text }]}>
                    {shipment.driver_name}
                  </Text>
                  {shipment.driver_phone && (
                    <Text style={[styles.driverPhone, { color: theme.textSecondary }]}>
                      {formatPhone(shipment.driver_phone)}
                    </Text>
                  )}
                </View>
                <TouchableOpacity style={styles.callButton} onPress={handleCallDriver}>
                  <Ionicons name="call" size={20} color="#fff" />
                </TouchableOpacity>
              </View>
            </Card>
          )}

          {/* Shipment Info */}
          <Card style={[styles.infoCard, { backgroundColor: theme.surface }]}>
            <Text style={[styles.cardTitle, { color: theme.text }]}>{t('shipment.details')}</Text>
            {shipment.description && (
              <View style={styles.infoRow}>
                <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('shipment.content')}</Text>
                <Text style={[styles.infoValue, { color: theme.text }]}>{shipment.description}</Text>
              </View>
            )}
            {shipment.weight_kg && (
              <View style={styles.infoRow}>
                <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('create.weightField')}</Text>
                <Text style={[styles.infoValue, { color: theme.text }]}>{t('create.weightValue', { kg: shipment.weight_kg })}</Text>
              </View>
            )}
            {shipment.service_type && (
              <View style={styles.infoRow}>
                <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('create.service')}</Text>
                <Text style={[styles.infoValue, { color: theme.text }]}>
                  {serviceLabel(shipment.service_type, t)}
                </Text>
              </View>
            )}
            {shipment.declared_value > 0 && (
              <View style={styles.infoRow}>
                <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('shipment.declaredValue')}</Text>
                <Text style={[styles.infoValue, { color: theme.text }]}>
                  {formatCurrency(shipment.declared_value)}
                </Text>
              </View>
            )}
            {shipment.created_at && (
              <View style={styles.infoRow}>
                <Text style={[styles.infoLabel, { color: theme.textSecondary }]}>{t('shipment.created')}</Text>
                <Text style={[styles.infoValue, { color: theme.text }]}>
                  {formatDateTime(shipment.created_at)}
                </Text>
              </View>
            )}
          </Card>

          {/* Actions */}
          <View style={styles.actions}>
            <Button
              title={t('shipment.callDriver')}
              onPress={handleCallDriver}
              variant="secondary"
              icon={<Ionicons name="call-outline" size={18} color={colors.primary[500]} />}
              style={styles.actionButton}
            />
            <Button
              title={t('shipment.share')}
              onPress={handleShareTracking}
              variant="secondary"
              icon={<Ionicons name="share-outline" size={18} color={colors.primary[500]} />}
              style={styles.actionButton}
            />
          </View>

          {shipment.status !== 'ENTREGADO' && shipment.status !== 'CANCELADO' && (
            <Button
              title={t('shipment.cancel')}
              onPress={handleCancel}
              variant="danger"
              loading={cancelling}
              disabled={cancelling}
              style={styles.cancelButton}
            />
          )}

          <View style={{ height: 40 }} />
        </View>
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  container: {
    flex: 1,
  },
  loadingContainer: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  mapContainer: {
    height: MAP_HEIGHT,
    position: 'relative',
  },
  mapPlaceholder: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    padding: spacing[4],
  },
  mapPlaceholderText: {
    fontSize: typography.fontSize.sm,
    textAlign: 'center',
    marginTop: spacing[2],
    marginBottom: spacing[3],
  },
  openMapsBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[1],
    paddingHorizontal: spacing[4],
    paddingVertical: spacing[2],
    borderRadius: borderRadius.md,
  },
  openMapsText: {
    color: '#fff',
    fontSize: typography.fontSize.sm,
    fontWeight: '600',
  },
  backOverlay: {
    position: 'absolute',
    top: spacing[10],
    left: spacing[4],
    width: 40,
    height: 40,
    borderRadius: 12,
    backgroundColor: 'rgba(255,255,255,0.95)',
    alignItems: 'center',
    justifyContent: 'center',
    ...shadows.md,
  },
  content: {
    paddingHorizontal: spacing[4],
    paddingTop: spacing[4],
  },
  statusCard: {
    marginBottom: spacing[4],
  },
  statusHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    marginBottom: spacing[4],
  },
  trackingLabel: {
    fontSize: typography.fontSize.xs,
    fontWeight: '500',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
  },
  trackingNumber: {
    fontSize: typography.fontSize.xl,
    fontWeight: '800',
    marginTop: 2,
  },
  routeContainer: {
    gap: spacing[2],
  },
  routePoint: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: spacing[3],
  },
  routeDot: {
    width: 10,
    height: 10,
    borderRadius: 5,
    marginTop: 5,
  },
  routeTextContainer: {
    flex: 1,
  },
  routeLabel: {
    fontSize: typography.fontSize.xs,
    fontWeight: '500',
    textTransform: 'uppercase',
    letterSpacing: 0.5,
  },
  routeAddress: {
    fontSize: typography.fontSize.base,
    fontWeight: '500',
    marginTop: 2,
  },
  routeLineContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    marginLeft: 4,
    gap: spacing[2],
  },
  routeLine: {
    flex: 1,
    height: 2,
  },
  timelineCard: {
    marginBottom: spacing[4],
  },
  cardTitle: {
    fontSize: typography.fontSize.lg,
    fontWeight: '700',
    marginBottom: spacing[4],
  },
  timelineStep: {
    flexDirection: 'row',
    marginBottom: 0,
  },
  timelineLeft: {
    alignItems: 'center',
    width: 32,
  },
  timelineIcon: {
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 2,
  },
  timelineEmptyDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
    backgroundColor: colors.neutral[300],
  },
  timelineConnector: {
    width: 2,
    flex: 1,
    minHeight: 24,
  },
  timelineContent: {
    flex: 1,
    paddingBottom: spacing[4],
    paddingLeft: spacing[3],
  },
  timelineLabel: {
    fontSize: typography.fontSize.base,
  },
  timelineCurrent: {
    fontSize: typography.fontSize.xs,
    fontWeight: '600',
    marginTop: 2,
  },
  driverCard: {
    marginBottom: spacing[4],
  },
  driverInfo: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: spacing[3],
  },
  driverAvatar: {
    width: 48,
    height: 48,
    borderRadius: 24,
    alignItems: 'center',
    justifyContent: 'center',
  },
  driverDetails: {
    flex: 1,
  },
  driverName: {
    fontSize: typography.fontSize.base,
    fontWeight: '600',
  },
  driverPhone: {
    fontSize: typography.fontSize.sm,
    marginTop: 2,
  },
  callButton: {
    width: 44,
    height: 44,
    borderRadius: 22,
    backgroundColor: colors.success[500],
    alignItems: 'center',
    justifyContent: 'center',
    ...shadows.sm,
  },
  infoCard: {
    marginBottom: spacing[4],
  },
  infoRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    paddingVertical: spacing[2],
    borderBottomWidth: 1,
    borderBottomColor: colors.neutral[100],
  },
  infoLabel: {
    fontSize: typography.fontSize.sm,
    flex: 1,
  },
  infoValue: {
    fontSize: typography.fontSize.sm,
    fontWeight: '500',
    flex: 1.5,
    textAlign: 'right',
  },
  actions: {
    flexDirection: 'row',
    gap: spacing[3],
    marginBottom: spacing[3],
  },
  actionButton: {
    flex: 1,
  },
  cancelButton: {
    width: '100%',
  },
});
