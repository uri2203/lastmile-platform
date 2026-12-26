import React, { useState, useRef, useEffect } from 'react';
import {
  View,
  Text,
  StyleSheet,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  TouchableOpacity,
  Animated,
  Dimensions,
  Alert,
  Linking,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { Ionicons } from '@expo/vector-icons';
import useAuth from '../hooks/useAuth';
import Input from '../shared/components/Input';
import Button from '../shared/components/Button';
import { post } from '../shared/api';
import { API_BASE_URL } from '../shared/constants';
import { formatRFC } from '../shared/formatters';
import { validateEmail, validatePassword, validateRequired, validateRFC } from '../shared/validators';
import { colors, typography, spacing, borderRadius, shadows } from '../shared/theme';
import { useI18n } from '../shared/i18n';
import { localizedError } from '../shared/errors';
import LanguagePicker from '../components/LanguagePicker';

const { width, height } = Dimensions.get('window');

export default function LoginScreen() {
  const { login, isLoading } = useAuth();
  const { t } = useI18n();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [emailError, setEmailError] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loginLoading, setLoginLoading] = useState(false);
  const [loginError, setLoginError] = useState('');

  const [showRegister, setShowRegister] = useState(false);
  const [registerName, setRegisterName] = useState('');
  const [registerRfc, setRegisterRfc] = useState('');
  const [registerEmail, setRegisterEmail] = useState('');
  const [registerPassword, setRegisterPassword] = useState('');
  const [registerErrors, setRegisterErrors] = useState({});
  const [registerLoading, setRegisterLoading] = useState(false);
  const [registerError, setRegisterError] = useState('');

  const fadeAnim = useRef(new Animated.Value(0)).current;
  const slideAnim = useRef(new Animated.Value(30)).current;
  const logoScale = useRef(new Animated.Value(0.8)).current;

  useEffect(() => {
    Animated.parallel([
      Animated.timing(fadeAnim, {
        toValue: 1,
        duration: 800,
        useNativeDriver: true,
      }),
      Animated.timing(slideAnim, {
        toValue: 0,
        duration: 800,
        useNativeDriver: true,
      }),
      Animated.spring(logoScale, {
        toValue: 1,
        friction: 4,
        useNativeDriver: true,
      }),
    ]).start();
  }, []);

  const validateForm = () => {
    let valid = true;
    setLoginError('');

    if (!email || !email.trim()) {
      setEmailError(t('login.userRequired'));
      valid = false;
    } else {
      setEmailError('');
    }

    if (!password || password.length < 4) {
      setPasswordError(t('val.passwordRequired'));
      valid = false;
    } else {
      setPasswordError('');
    }

    return valid;
  };

  const handleLogin = async () => {
    if (!validateForm()) return;

    setLoginLoading(true);
    setLoginError('');
    try {
      await login(email.trim(), password);
    } catch (error) {
      if (error?.data?.email_verification_required) {
        setLoginError(t('register.verifyEmail'));
      } else {
        setLoginError(localizedError(error, 'login.genericError'));
      }
    } finally {
      setLoginLoading(false);
    }
  };

  const handleCreateAccount = () => {
    setLoginError('');
    setRegisterError('');
    setRegisterErrors({});
    setShowRegister(true);
  };

  const validateRegister = () => {
    const errors = {};
    const nameCheck = validateRequired(registerName, t('register.nameField'));
    if (!nameCheck.valid) errors.name = nameCheck.error;
    const emailCheck = validateEmail(registerEmail);
    if (!emailCheck.valid) errors.email = emailCheck.error;
    const rfcCheck = validateRFC(registerRfc);
    if (!rfcCheck.valid) errors.rfc = rfcCheck.error;
    const passwordCheck = validatePassword(registerPassword);
    if (!passwordCheck.valid) errors.password = passwordCheck.error;
    setRegisterErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleRegister = async () => {
    if (!validateRegister()) return;

    setRegisterLoading(true);
    setRegisterError('');
    const identifier = registerEmail.trim();
    try {
      const response = await post(
        '/api/mobile/client/register',
        {
          nombre: registerName.trim(),
          rfc: formatRFC(registerRfc),
          email: identifier,
          password: registerPassword,
        },
        false
      );

      if (response?.success === false) {
        const failure = new Error(response.error || t('register.createError'));
        failure.data = response;
        throw failure;
      }

      try {
        await login(response?.login || identifier, registerPassword);
      } catch (loginErr) {
        if (loginErr?.data?.email_verification_required || loginErr?.status === 403) {
          setShowRegister(false);
          setLoginError(t('register.createdVerify'));
          return;
        }
        throw loginErr;
      }
    } catch (error) {
      const message = localizedError(error, 'register.error');
      if (!error?.status && !error?.data?.email_verification_required) {
        Alert.alert(t('register.title'), message);
      }
      setRegisterError(message);
    } finally {
      setRegisterLoading(false);
    }
  };

  return (
    <View style={styles.container}>
      <LinearGradient
        colors={['#312e81', '#4f46e5', '#6366f1']}
        style={styles.gradient}
        start={{ x: 0, y: 0 }}
        end={{ x: 1, y: 1 }}
      >
        <KeyboardAvoidingView
          style={styles.flex}
          behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
        >
          <ScrollView
            contentContainerStyle={styles.scrollContent}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
          >
            <Animated.View
              style={[
                styles.content,
                {
                  opacity: fadeAnim,
                  transform: [{ translateY: slideAnim }],
                },
              ]}
            >
              <Animated.View
                style={[styles.logoContainer, { transform: [{ scale: logoScale }] }]}
              >
                <View style={styles.logo}>
                  <Ionicons name="cube" size={40} color="#ffffff" />
                </View>
                <Text style={styles.appName}>Last Mile</Text>
                <Text style={styles.appSubtitle}>{t('login.clientSubtitle')}</Text>
              </Animated.View>

              {!showRegister ? (
                <View style={styles.formCard}>
                  <Text style={styles.formTitle}>{t('login.title')}</Text>
                  <Text style={styles.formSubtitle}>{t('login.subtitle')}</Text>

                  {loginError ? (
                    <View style={styles.errorBanner}>
                      <Ionicons name="alert-circle" size={18} color={colors.error[600]} />
                      <Text style={styles.errorBannerText}>{loginError}</Text>
                    </View>
                  ) : null}

                  <Input
                    label={t('login.user')}
                    value={email}
                    onChangeText={(text) => {
                      setEmail(text);
                      if (emailError) setEmailError('');
                      if (loginError) setLoginError('');
                    }}
                    placeholder={t('login.userPlaceholder')}
                    error={emailError}
                    autoCapitalize="none"
                    autoCorrect={false}
                    icon={<Ionicons name="person-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label={t('login.password')}
                    value={password}
                    onChangeText={(text) => {
                      setPassword(text);
                      if (passwordError) setPasswordError('');
                      if (loginError) setLoginError('');
                    }}
                    placeholder={t('login.passwordPlaceholder')}
                    error={passwordError}
                    secureTextEntry={!showPassword}
                    icon={<Ionicons name="lock-closed-outline" size={20} color={colors.neutral[400]} />}
                    rightIcon={
                      <TouchableOpacity onPress={() => setShowPassword(!showPassword)}>
                        <Ionicons
                          name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                          size={20}
                          color={colors.neutral[400]}
                        />
                      </TouchableOpacity>
                    }
                    required
                  />

                  <Button
                    title={t('login.submit')}
                    onPress={handleLogin}
                    loading={loginLoading}
                    disabled={loginLoading}
                    size="lg"
                    style={styles.loginButton}
                  />

                  <TouchableOpacity style={styles.createAccountLink} onPress={handleCreateAccount}>
                    <Text style={styles.createAccountText}>
                      {t('register.noAccount')}{' '}
                      <Text style={styles.createAccountBold}>{t('register.title')}</Text>
                    </Text>
                  </TouchableOpacity>
                </View>
              ) : (
                <View style={styles.formCard}>
                  <Text style={styles.formTitle}>{t('register.title')}</Text>
                  <Text style={styles.formSubtitle}>{t('register.subtitle')}</Text>

                  {registerError ? (
                    <View style={styles.errorBanner}>
                      <Ionicons name="alert-circle" size={18} color={colors.error[600]} />
                      <Text style={styles.errorBannerText}>{registerError}</Text>
                    </View>
                  ) : null}

                  <Input
                    label={t('register.name')}
                    value={registerName}
                    onChangeText={(text) => {
                      setRegisterName(text);
                      setRegisterErrors((prev) => ({ ...prev, name: '' }));
                    }}
                    placeholder={t('register.namePlaceholder')}
                    error={registerErrors.name}
                    icon={<Ionicons name="person-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label={t('register.email')}
                    value={registerEmail}
                    onChangeText={(text) => {
                      setRegisterEmail(text);
                      setRegisterErrors((prev) => ({ ...prev, email: '' }));
                    }}
                    placeholder={t('register.emailPlaceholder')}
                    error={registerErrors.email}
                    keyboardType="email-address"
                    autoCapitalize="none"
                    autoCorrect={false}
                    icon={<Ionicons name="mail-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label={t('profile.rfc')}
                    value={registerRfc}
                    onChangeText={(text) => {
                      setRegisterRfc(text);
                      setRegisterErrors((prev) => ({ ...prev, rfc: '' }));
                    }}
                    placeholder={t('register.rfcPlaceholder')}
                    error={registerErrors.rfc}
                    autoCapitalize="characters"
                    icon={<Ionicons name="document-text-outline" size={20} color={colors.neutral[400]} />}
                    required
                  />

                  <Input
                    label={t('login.password')}
                    value={registerPassword}
                    onChangeText={(text) => {
                      setRegisterPassword(text);
                      setRegisterErrors((prev) => ({ ...prev, password: '' }));
                    }}
                    placeholder={t('register.passwordPlaceholder')}
                    error={registerErrors.password}
                    secureTextEntry={!showPassword}
                    icon={<Ionicons name="lock-closed-outline" size={20} color={colors.neutral[400]} />}
                    rightIcon={
                      <TouchableOpacity onPress={() => setShowPassword(!showPassword)}>
                        <Ionicons
                          name={showPassword ? 'eye-off-outline' : 'eye-outline'}
                          size={20}
                          color={colors.neutral[400]}
                        />
                      </TouchableOpacity>
                    }
                    required
                  />

                  <Button
                    title={t('register.title')}
                    onPress={handleRegister}
                    loading={registerLoading}
                    disabled={registerLoading}
                    size="lg"
                    style={styles.loginButton}
                  />

                  <TouchableOpacity
                    style={styles.createAccountLink}
                    onPress={() => {
                      setShowRegister(false);
                      setRegisterError('');
                      setLoginError('');
                    }}
                  >
                    <Text style={styles.createAccountText}>
                      {t('register.haveAccount')}{' '}
                      <Text style={styles.createAccountBold}>{t('register.signIn')}</Text>
                    </Text>
                  </TouchableOpacity>
                </View>
              )}

              <View style={styles.footer}>
                <Ionicons name="shield-checkmark" size={16} color="rgba(255,255,255,0.6)" />
                <Text style={styles.footerText}>{t('login.secure')}</Text>
              </View>
              <TouchableOpacity
                onPress={() => Linking.openURL(`${API_BASE_URL}/legal/aviso-privacidad.html`)}
                style={styles.privacyLink}
              >
                <Text style={styles.privacyText}>{t('common.privacy')}</Text>
              </TouchableOpacity>
              <LanguagePicker variant="light" />
            </Animated.View>
          </ScrollView>
        </KeyboardAvoidingView>
      </LinearGradient>
    </View>
  );
}

const styles = StyleSheet.create({
  privacyLink: {
    alignSelf: 'center',
    marginTop: spacing[4],
    padding: spacing[2],
  },
  privacyText: {
    fontSize: typography.fontSize.sm,
    color: 'rgba(255,255,255,0.85)',
    textDecorationLine: 'underline',
  },
  container: {
    flex: 1,
  },
  gradient: {
    flex: 1,
  },
  flex: {
    flex: 1,
  },
  scrollContent: {
    flexGrow: 1,
    justifyContent: 'center',
    paddingHorizontal: spacing[6],
    paddingVertical: spacing[10],
  },
  content: {
    alignItems: 'center',
  },
  logoContainer: {
    alignItems: 'center',
    marginBottom: spacing[8],
  },
  logo: {
    width: 88,
    height: 88,
    borderRadius: 22,
    backgroundColor: 'rgba(255,255,255,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: spacing[4],
    borderWidth: 2,
    borderColor: 'rgba(255,255,255,0.2)',
  },
  appName: {
    fontSize: typography.fontSize['3xl'],
    fontWeight: '800',
    color: '#ffffff',
    letterSpacing: -0.5,
  },
  appSubtitle: {
    fontSize: typography.fontSize.lg,
    fontWeight: '500',
    color: 'rgba(255,255,255,0.7)',
    marginTop: -2,
  },
  formCard: {
    backgroundColor: '#ffffff',
    borderRadius: borderRadius.xl,
    padding: spacing[6],
    width: '100%',
    ...shadows.xl,
  },
  formTitle: {
    fontSize: typography.fontSize['2xl'],
    fontWeight: '700',
    color: colors.neutral[900],
    marginBottom: spacing[1],
  },
  formSubtitle: {
    fontSize: typography.fontSize.sm,
    color: colors.neutral[500],
    marginBottom: spacing[6],
  },
  errorBanner: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: colors.error[50],
    borderRadius: borderRadius.md,
    padding: spacing[3],
    marginBottom: spacing[4],
    borderWidth: 1,
    borderColor: colors.error[100],
  },
  errorBannerText: {
    fontSize: typography.fontSize.sm,
    color: colors.error[600],
    marginLeft: spacing[2],
    flex: 1,
  },
  loginButton: {
    width: '100%',
    marginTop: spacing[2],
  },
  createAccountLink: {
    marginTop: spacing[5],
    alignItems: 'center',
  },
  createAccountText: {
    fontSize: typography.fontSize.sm,
    color: colors.neutral[500],
  },
  createAccountBold: {
    color: colors.primary[500],
    fontWeight: '700',
  },
  footer: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: spacing[6],
  },
  footerText: {
    fontSize: typography.fontSize.xs,
    color: 'rgba(255,255,255,0.6)',
    marginLeft: spacing[2],
  },
});
