/**
 * Regression: authenticated navigation composition.
 *
 * AuthNavigator owns the app's root NavigationContainer (and the linking
 * config). Its Main screen used to mount AppNavigator as-is, which created a
 * second NavigationContainer and caused a render error on iOS after sign-in.
 *
 * These tests use the real AuthNavigator and AppNavigator (only screens and
 * auth state are stubbed) so they exercise the actual nesting behavior.
 */

import React from 'react';
import { render, waitFor } from '@testing-library/react-native';
import { NavigationContainer } from '@react-navigation/native';
import { mockAllScreens, SCREEN_TEST_IDS } from '../helpers/navigationMocks';

// Mock screens and icons only — navigation containers and navigators stay real.
mockAllScreens();

jest.mock('@expo/vector-icons', () => ({
  Ionicons: 'Ionicons',
}));

jest.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    isLoading: false,
    user: { id: 'user-1', email: 'test@example.com' },
    token: 'test-token',
    login: jest.fn(),
    logout: jest.fn(),
    register: jest.fn(),
    refreshToken: jest.fn(),
  }),
}));

// require() AFTER the mocks are registered so AppNavigator picks up the
// mocked screens.
const { AuthNavigator } = require('../../navigation/AuthNavigator');
const { AppNavigator } = require('../../navigation/AppNavigator');

describe('Authenticated navigation composition', () => {
  it('renders workflow tabs under AuthNavigator without a nested NavigationContainer', async () => {
    const { getByTestId, UNSAFE_getAllByType } = render(<AuthNavigator />);

    await waitFor(() => {
      expect(getByTestId(SCREEN_TEST_IDS.WORKFLOWS_LIST)).toBeTruthy();
    });

    // AuthNavigator remains the single root container owner.
    expect(UNSAFE_getAllByType(NavigationContainer)).toHaveLength(1);
  });

  it('keeps AppNavigator standalone rendering wrapped in its own container', () => {
    const { UNSAFE_getAllByType } = render(<AppNavigator />);

    expect(UNSAFE_getAllByType(NavigationContainer)).toHaveLength(1);
  });
});
